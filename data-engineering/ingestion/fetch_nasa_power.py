"""
HydroAI - Stage 1: NASA POWER data ingestion
============================================

Downloads daily NASA POWER data (rainfall, temperature, soil wetness, snow depth)
for the same 12 Indus Basin points used for the Open-Meteo weather data, and
stores the exact API response in the Bronze (raw) layer.

Data source
-----------
NASA POWER (Prediction Of Worldwide Energy Resources), Daily API:
https://power.larc.nasa.gov/docs/services/api/temporal/daily/
No account or API key is required. Most variables come from NASA's MERRA-2
reanalysis (~50 km grid); precipitation is a bias-corrected product.

IMPORTANT - what this data is (and is not)
------------------------------------------
- MODELLED / REANALYSIS data on a coarse (~50 km) grid, NOT station measurements.
- Days are in LOCAL SOLAR TIME (LST), not UTC like the GloFAS and Open-Meteo data.
  At these longitudes that is a shift of about 4.5-5 hours; record it, handle it in Stage 2.
- Missing values are written by the API as -999. They are kept as-is in the raw
  file and turned into NULL by the database loader.

Output (Bronze layer, never edited by hand)
-------------------------------------------
data/raw/nasa_power/<point_id>_<start>_<end>.json
data/raw/nasa_power/<point_id>_<start>_<end>.meta.json

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/fetch_nasa_power.py
python data-engineering/ingestion/fetch_nasa_power.py --point gilgit
python data-engineering/ingestion/fetch_nasa_power.py --force
"""

import argparse
import hashlib
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import requests

# Reuse the same sample points as the Open-Meteo script, so every source covers
# exactly the same locations. (Python finds this module because it is in the same folder.)
from fetch_openmeteo_weather import POINTS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "nasa_power"

API_URL = "https://power.larc.nasa.gov/api/temporal/daily/point"
COMMUNITY = "AG"  # "AG" = agroclimatology units (mm/day, °C), suited to hydrology

PARAMETERS = [
    "PRECTOTCORR",  # mm/day      precipitation, bias-corrected
    "T2M",          # °C          mean air temperature at 2 m
    "T2M_MAX",      # °C
    "T2M_MIN",      # °C
    "GWETTOP",      # 0-1         surface soil wetness (fraction of saturation)
    "GWETROOT",     # 0-1         root-zone soil wetness
    "SNODP",        # cm          snow depth
    "EVPTRNS",      # MJ/m²/day   evapotranspiration energy flux
]
FILL_VALUE = -999.0

DEFAULT_START = "1997-01-01"
DEFAULT_END = "2025-12-31"

REQUEST_TIMEOUT_SECONDS = 180
MAX_ATTEMPTS = 3
PAUSE_BETWEEN_POINTS_SECONDS = 2


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download NASA POWER daily data (raw / Bronze layer).")
    parser.add_argument("--point", choices=list(POINTS) + ["all"], default="all")
    parser.add_argument("--start", default=DEFAULT_START, help="Start date YYYY-MM-DD (default: %(default)s).")
    parser.add_argument("--end", default=DEFAULT_END, help="End date YYYY-MM-DD (default: %(default)s).")
    parser.add_argument("--force", action="store_true", help="Download again even if the file already exists.")
    return parser.parse_args()


def validate_dates(start_text: str, end_text: str) -> tuple[date, date]:
    try:
        start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
    except ValueError as error:
        sys.exit(f"Invalid date: {error}. Use the format YYYY-MM-DD.")
    if end < start:
        sys.exit(f"End date {end} is before start date {start}.")
    if end >= date.today():
        sys.exit(f"End date {end} is not in the past. This script downloads historical data only.")
    return start, end


def download_power(point: dict, start: date, end: date) -> tuple[dict, str]:
    """Request daily NASA POWER data for one point, retrying on network/server errors."""
    params = {
        "parameters": ",".join(PARAMETERS),
        "community": COMMUNITY,
        "latitude": point["latitude"],
        "longitude": point["longitude"],
        "start": start.strftime("%Y%m%d"),  # POWER uses YYYYMMDD
        "end": end.strftime("%Y%m%d"),
        "format": "JSON",
    }
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = requests.get(API_URL, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
        except requests.RequestException as error:
            print(f"  Attempt {attempt}/{MAX_ATTEMPTS} failed: {error}")
        else:
            if response.status_code == 200:
                return response.json(), response.url
            if 400 <= response.status_code < 500 and response.status_code != 429:
                sys.exit(f"API rejected the request (HTTP {response.status_code}): {response.text[:500]}")
            print(f"  Attempt {attempt}/{MAX_ATTEMPTS}: HTTP {response.status_code}: {response.text[:200]}")
        if attempt < MAX_ATTEMPTS:
            time.sleep(10 * attempt)
    sys.exit("Download failed after all attempts. Check your internet connection and try again.")


def check_response(payload: dict, point_id: str, start: date, end: date) -> dict:
    """Confirm every parameter has one value per day; count fill values; summarise."""
    data = payload.get("properties", {}).get("parameter", {})
    expected_days = (end - start).days + 1
    summary = {"expected_days": expected_days, "variables": {}}
    for parameter in PARAMETERS:
        series = data.get(parameter)
        if series is None or len(series) != expected_days:
            got = "missing" if series is None else f"{len(series)} days"
            sys.exit(f"[{point_id}] {parameter}: expected {expected_days} days, got {got}.")
        valid = [v for v in series.values() if v != FILL_VALUE]
        summary["variables"][parameter] = {
            "unit": payload.get("parameters", {}).get(parameter, {}).get("units"),
            "missing": len(series) - len(valid),
            "min": round(min(valid), 3) if valid else None,
            "mean": round(sum(valid) / len(valid), 3) if valid else None,
            "max": round(max(valid), 3) if valid else None,
        }
    days = sorted(data[PARAMETERS[0]])
    summary["first_date"], summary["last_date"] = days[0], days[-1]
    return summary


def save_raw(payload: dict, request_url: str, point_id: str, point: dict, start: date, end: date,
             summary: dict, raw_path: Path, meta_path: Path) -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    raw_bytes = json.dumps(payload).encode("utf-8")
    raw_path.write_bytes(raw_bytes)
    longitude, latitude, elevation = (payload.get("geometry", {}).get("coordinates") or [None, None, None])[:3]
    metadata = {
        "dataset": "nasa_power_daily",
        "data_type": "modelled_reanalysis",
        "is_observed_station_data": False,
        "source": "NASA POWER Daily API (MERRA-2 based)",
        "source_documentation": "https://power.larc.nasa.gov/docs/services/api/temporal/daily/",
        "api_version": payload.get("header", {}).get("api", {}).get("version"),
        "underlying_sources": payload.get("header", {}).get("sources"),
        "time_standard": payload.get("header", {}).get("time_standard"),  # "LST" = local solar time
        "fill_value": FILL_VALUE,
        "request_url": request_url,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "point_id": point_id,
        "point_name": point["name"],
        "requested_latitude": point["latitude"],
        "requested_longitude": point["longitude"],
        "returned_latitude": latitude,
        "returned_longitude": longitude,
        "grid_elevation_m": elevation,
        "requested_start": start.isoformat(),
        "requested_end": end.isoformat(),
        "summary": summary,
        "raw_file": raw_path.name,
        "raw_file_sha256": hashlib.sha256(raw_bytes).hexdigest(),
    }
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    args = parse_arguments()
    start, end = validate_dates(args.start, args.end)
    point_ids = list(POINTS) if args.point == "all" else [args.point]

    print("Source: NASA POWER (MERRA-2 based, MODELLED reanalysis, not station data)")
    print(f"Period: {start} to {end}, {len(point_ids)} point(s)\n")

    downloaded, skipped = 0, 0
    for index, point_id in enumerate(point_ids):
        point = POINTS[point_id]
        base_name = f"{point_id}_{start.isoformat()}_{end.isoformat()}"
        raw_path, meta_path = RAW_DIR / f"{base_name}.json", RAW_DIR / f"{base_name}.meta.json"
        if meta_path.exists() and not args.force:
            print(f"[{point_id}] already downloaded - skipped (use --force to re-download)")
            skipped += 1
            continue

        print(f"[{point_id}] {point['name']}", flush=True)
        payload, request_url = download_power(point, start, end)
        summary = check_response(payload, point_id, start, end)
        save_raw(payload, request_url, point_id, point, start, end, summary, raw_path, meta_path)
        downloaded += 1

        variables = summary["variables"]
        missing = {name: v["missing"] for name, v in variables.items() if v["missing"]}
        print(f"  Days      : {summary['expected_days']}, missing values: {missing or 'none'}")
        print(f"  Precip    : mean {variables['PRECTOTCORR']['mean']} mm/day, max {variables['PRECTOTCORR']['max']}")
        print(f"  Temp mean : {variables['T2M']['mean']} °C   Snow depth max: {variables['SNODP']['max']} cm")
        print(f"  Saved     : {raw_path.relative_to(PROJECT_ROOT)}\n", flush=True)

        if index < len(point_ids) - 1:
            time.sleep(PAUSE_BETWEEN_POINTS_SECONDS)

    print(f"Done. Downloaded {downloaded}, skipped {skipped} (already present).")


if __name__ == "__main__":
    main()
