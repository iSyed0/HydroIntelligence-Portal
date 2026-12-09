"""
HydroAI - Stage 1: Data ingestion
=================================

Downloads historical daily river discharge for Indus River sites and stores the
exact API response in the Bronze (raw) layer.

Data source
-----------
Copernicus GloFAS (Global Flood Awareness System) river discharge, served by the
Open-Meteo Flood API: https://open-meteo.com/en/docs/flood-api
No account or API key is required.

IMPORTANT - what this data is (and is not)
------------------------------------------
This is MODELLED / REANALYSIS discharge produced by a hydrological model on a
~5 km grid. It is NOT a measurement from a physical river gauge, and must never
be presented as an observed station record (e.g. from WAPDA or FFD).
Every metadata file written by this script records that fact.

Output (Bronze layer, never edited by hand)
-------------------------------------------
data/raw/glofas/<site_id>_<product>_<start>_<end>.json       exact API response, unmodified
data/raw/glofas/<site_id>_<product>_<start>_<end>.meta.json  what / where / when / how it was downloaded

Two GloFAS products (--product)
-------------------------------
consolidated  GloFAS v4 CONSOLIDATED REANALYSIS (models=consolidated_v4). One consistent
              model run over the whole period - used for training and testing.
              It ends some months before today (tested Dec 2026: last day 2025-05-31).
operational   GloFAS v4 "seamless" series (models=seamless_v4): the reanalysis, extended
              with values from the OPERATIONAL forecast system for recent days. Stored
              with data_type 'modelled_operational' and used only as the latest input for
              live forecasts - never mixed into training. (Tested Dec 2026: from
              2023-08-05 onward this series differs from the consolidated reanalysis.)

Usage (run from the HydroAI folder with the virtual environment active)
-----------------------------------------------------------------------
python data-engineering/ingestion/fetch_glofas_discharge.py
python data-engineering/ingestion/fetch_glofas_discharge.py --site sukkur
python data-engineering/ingestion/fetch_glofas_discharge.py --site kalabagh --start 2000-01-01 --end 2020-12-31
python data-engineering/ingestion/fetch_glofas_discharge.py --product operational      # 2025-06-01 to yesterday
"""

import argparse
import hashlib
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# parents[2] = HydroAI/  (this file is HydroAI/data-engineering/ingestion/<file>)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "glofas"

API_URL = "https://flood-api.open-meteo.com/v1/flood"

# Sites to download. The API snaps each coordinate to the nearest ~5 km model
# grid cell, and a cell only a few km off the river returns a tiny side stream.
# These coordinates were tested and land on cells on the Indus main stem.
# To add a site: add an entry here, run the script, and check the mean-flow
# check below passes.
SITES = {
    "kalabagh": {
        "name": "Indus River near Kalabagh (Jinnah Barrage), Punjab",
        "latitude": 32.96,
        "longitude": 71.55,
    },
    "sukkur": {
        "name": "Indus River near Sukkur Barrage, Sindh",
        "latitude": 27.68,
        "longitude": 68.85,
    },
}

# The API accepts dates from 1984-01-01, but when tested (Dec 2026) it returned
# only empty values (null) for every day before 1997-01-01. So the default starts in 1997.
EARLIEST_DATE = date(1984, 1, 1)
DEFAULT_START = "1997-01-01"
# Per product: Open-Meteo model name, label, source text and default period.
PRODUCTS = {
    "consolidated": {
        "models": "consolidated_v4",
        "data_type": "modelled_reanalysis",
        "source": "Copernicus GloFAS v4 consolidated reanalysis via Open-Meteo Flood API",
        "default_start": "1997-01-01",
        "default_end": "2025-05-31",   # last consolidated day available when tested (Dec 2026)
    },
    "operational": {
        "models": "seamless_v4",
        "data_type": "modelled_operational",
        "source": "Copernicus GloFAS v4 operational run (not reanalysis) via Open-Meteo Flood API",
        "default_start": "2025-06-01",  # the day after the consolidated reanalysis ends
        "default_end": None,            # None = yesterday
    },
}

# The Indus main stem carries thousands of m3/s on average. If a site's mean is
# far below this, the coordinate has almost certainly snapped to the wrong cell.
MIN_EXPECTED_MEAN_M3S = 500.0

REQUEST_TIMEOUT_SECONDS = 60
MAX_ATTEMPTS = 3


# ---------------------------------------------------------------------------
# Functions
# ---------------------------------------------------------------------------

def parse_arguments() -> argparse.Namespace:
    """Read --site, --product, --start and --end from the command line."""
    parser = argparse.ArgumentParser(description="Download GloFAS river discharge (raw / Bronze layer).")
    parser.add_argument("--site", choices=list(SITES) + ["all"], default="all",
                        help="Which site to download (default: all).")
    parser.add_argument("--product", choices=list(PRODUCTS), default="consolidated",
                        help="consolidated reanalysis (default) or recent operational values.")
    parser.add_argument("--start", help="Start date YYYY-MM-DD (default depends on --product).")
    parser.add_argument("--end", help="End date YYYY-MM-DD (default depends on --product; operational: yesterday).")
    args = parser.parse_args()
    product = PRODUCTS[args.product]
    args.start = args.start or product["default_start"]
    args.end = args.end or product["default_end"] or (date.today() - timedelta(days=1)).isoformat()
    return args


def validate_dates(start_text: str, end_text: str) -> tuple[date, date]:
    """Turn the date strings into dates and reject impossible ranges before calling the API."""
    try:
        start = date.fromisoformat(start_text)
        end = date.fromisoformat(end_text)
    except ValueError as error:
        sys.exit(f"Invalid date: {error}. Use the format YYYY-MM-DD.")

    if start < EARLIEST_DATE:
        sys.exit(f"Start date {start} is before {EARLIEST_DATE}, the first date GloFAS provides.")
    if end < start:
        sys.exit(f"End date {end} is before start date {start}.")
    if end >= date.today():
        sys.exit(f"End date {end} is not in the past. This script downloads historical data only.")
    return start, end


def download_discharge(site: dict, start: date, end: date, product: str) -> tuple[dict, str]:
    """
    Request daily discharge for one site from the API.

    Returns the parsed JSON and the exact URL used (saved later for traceability).
    Retries a few times on network errors or server errors (5xx); stops at once
    on a client error (4xx), because retrying a bad request will not fix it.
    """
    params = {
        "latitude": site["latitude"],
        "longitude": site["longitude"],
        "daily": "river_discharge",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "models": PRODUCTS[product]["models"],
    }

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = requests.get(API_URL, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
        except requests.RequestException as error:
            print(f"  Attempt {attempt}/{MAX_ATTEMPTS} failed: {error}")
        else:
            if response.status_code == 200:
                return response.json(), response.url
            # Open-Meteo explains errors as {"error": true, "reason": "..."}
            try:
                reason = response.json().get("reason", response.text)
            except ValueError:
                reason = response.text
            if 400 <= response.status_code < 500:
                sys.exit(f"API rejected the request (HTTP {response.status_code}): {reason}")
            print(f"  Attempt {attempt}/{MAX_ATTEMPTS}: server error HTTP {response.status_code}: {reason}")

        if attempt < MAX_ATTEMPTS:
            time.sleep(5 * attempt)  # wait 5 s, then 10 s

    sys.exit("Download failed after all attempts. Check your internet connection and try again.")


def check_response(payload: dict, site_id: str, start: date, end: date) -> dict:
    """
    Check the response has the shape we expect and return basic statistics.

    This only checks the download is usable. Proper cleaning and validation is Stage 2.
    """
    daily = payload.get("daily")
    fields = [k for k in (daily or {}) if k.startswith("river_discharge")]
    if not daily or "time" not in daily or len(fields) != 1:
        sys.exit(f"[{site_id}] Unexpected response: expected one river_discharge field. Keys: {list(daily or payload)}")

    dates = daily["time"]
    values = daily[fields[0]]
    if len(dates) != len(values):
        sys.exit(f"[{site_id}] {len(dates)} dates but {len(values)} values - response is inconsistent.")

    expected_days = (end - start).days + 1
    valid_values = [v for v in values if v is not None]
    if not valid_values:
        sys.exit(f"[{site_id}] Every discharge value is missing.")

    mean_flow = sum(valid_values) / len(valid_values)
    if mean_flow < MIN_EXPECTED_MEAN_M3S:
        sys.exit(
            f"[{site_id}] Mean discharge is only {mean_flow:.1f} m3/s. The coordinate probably snapped "
            f"to a grid cell off the main river (cell used: {payload.get('latitude')}, "
            f"{payload.get('longitude')}). Adjust the site coordinates. Nothing was saved."
        )

    return {
        "expected_days": expected_days,
        "returned_days": len(dates),
        "missing_values": len(values) - len(valid_values),
        "first_date": dates[0],
        "last_date": dates[-1],
        "min_m3s": round(min(valid_values), 2),
        "max_m3s": round(max(valid_values), 2),
        "mean_m3s": round(mean_flow, 2),
        "unit": payload.get("daily_units", {}).get(fields[0]),
        "field": fields[0],
        "last_date_with_value": max(d for d, v in zip(dates, values) if v is not None),
    }


def save_raw(payload: dict, request_url: str, site_id: str, site: dict,
             start: date, end: date, stats: dict, product: str) -> tuple[Path, Path]:
    """
    Save the exact API response, plus a metadata file describing where it came from.

    The raw file is written byte-for-byte as received and never modified afterwards;
    the SHA-256 checksum lets later stages confirm it is unchanged.
    """
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    base_name = f"{site_id}_{product}_{start.isoformat()}_{end.isoformat()}"
    raw_path = RAW_DIR / f"{base_name}.json"
    meta_path = RAW_DIR / f"{base_name}.meta.json"

    raw_bytes = json.dumps(payload).encode("utf-8")
    raw_path.write_bytes(raw_bytes)

    metadata = {
        "dataset": "river_discharge",
        "data_type": PRODUCTS[product]["data_type"],
        "is_observed_gauge_data": False,
        "glofas_product": product,
        "open_meteo_model": PRODUCTS[product]["models"],
        "source": PRODUCTS[product]["source"],
        "source_documentation": "https://open-meteo.com/en/docs/flood-api",
        "request_url": request_url,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "site_id": site_id,
        "site_name": site["name"],
        "requested_latitude": site["latitude"],
        "requested_longitude": site["longitude"],
        "grid_cell_latitude": payload.get("latitude"),
        "grid_cell_longitude": payload.get("longitude"),
        "requested_start": start.isoformat(),
        "requested_end": end.isoformat(),
        "summary": stats,
        "raw_file": raw_path.name,
        "raw_file_sha256": hashlib.sha256(raw_bytes).hexdigest(),
    }
    meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return raw_path, meta_path


def main() -> None:
    args = parse_arguments()
    start, end = validate_dates(args.start, args.end)
    site_ids = list(SITES) if args.site == "all" else [args.site]

    print(f"Source: {PRODUCTS[args.product]['source']} (MODELLED, not gauge observations)")
    print(f"Period: {start} to {end}\n")

    for site_id in site_ids:
        site = SITES[site_id]
        print(f"[{site_id}] {site['name']}")
        payload, request_url = download_discharge(site, start, end, args.product)
        stats = check_response(payload, site_id, start, end)
        raw_path, meta_path = save_raw(payload, request_url, site_id, site, start, end, stats, args.product)

        print(f"  Grid cell used : {payload.get('latitude')}, {payload.get('longitude')}")
        print(f"  Days           : {stats['returned_days']} returned / {stats['expected_days']} expected, "
              f"{stats['missing_values']} missing")
        print(f"  Date range     : {stats['first_date']} to {stats['last_date']} "
              f"(last day with a value: {stats['last_date_with_value']})")
        print(f"  Discharge      : min {stats['min_m3s']}, mean {stats['mean_m3s']}, "
              f"max {stats['max_m3s']} {stats['unit']}")
        print(f"  Saved          : {raw_path.relative_to(PROJECT_ROOT)}")
        print(f"                   {meta_path.relative_to(PROJECT_ROOT)}\n")

    print("Done.")


if __name__ == "__main__":
    main()
