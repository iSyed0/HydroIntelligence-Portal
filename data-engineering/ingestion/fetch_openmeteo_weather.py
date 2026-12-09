"""
HydroAI - Stage 1: Weather data ingestion (rainfall, snow, temperature, soil moisture)
=====================================================================================

Downloads daily historical weather for sample points across the Indus Basin and
stores the exact API response in the Bronze (raw) layer.

Data source
-----------
ECMWF ERA5 reanalysis, served by the Open-Meteo Historical Weather API:
https://open-meteo.com/en/docs/historical-weather-api
No account or API key is required.
(ERA5-Land was tested first but returned empty rainfall through this API, so ERA5 is used.)

IMPORTANT - what this data is (and is not)
------------------------------------------
This is MODELLED / REANALYSIS weather on a ~25 km grid. It is NOT data from a weather
station or rain gauge. The "points" below are just locations where we sample the grid;
they are not meteorological stations.

Why many points, not just the river sites?
------------------------------------------
River flow at Kalabagh depends on rain and snowmelt far upstream (Karakoram, Hindu Kush,
Kabul basin), not on rain at Kalabagh itself. So we sample the upstream catchment.
Known gap: the Indus headwaters in Tibet are not sampled yet.

Output (Bronze layer, never edited by hand)
-------------------------------------------
data/raw/open_meteo_weather/<point_id>_<start>_<end>.json
data/raw/open_meteo_weather/<point_id>_<start>_<end>.meta.json

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/fetch_openmeteo_weather.py            # all points
python data-engineering/ingestion/fetch_openmeteo_weather.py --point gilgit
python data-engineering/ingestion/fetch_openmeteo_weather.py --force    # re-download existing files

Points already downloaded are skipped, so if the free daily limit stops a run,
simply run the same command again later and it continues where it stopped.
"""

import argparse
import hashlib
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "open_meteo_weather"

API_URL = "https://archive-api.open-meteo.com/v1/archive"
WEATHER_MODEL = "era5"

# Daily variables requested, and their units as returned by the API.
DAILY_VARIABLES = [
    "precipitation_sum",             # mm   (rain + snow water equivalent)
    "snowfall_sum",                  # cm
    "temperature_2m_mean",           # °C
    "temperature_2m_max",            # °C
    "temperature_2m_min",            # °C
    "et0_fao_evapotranspiration",    # mm   (water demand of the atmosphere)
    "soil_moisture_0_to_7cm_mean",   # m³/m³
    "soil_moisture_7_to_28cm_mean",  # m³/m³
]

# Same period as the discharge data, so the two line up day by day.
DEFAULT_START = "1997-01-01"
DEFAULT_END = "2025-12-31"
# Daily totals are calculated over UTC days, to match the GloFAS discharge days.
TIMEZONE = "GMT"

# Sample points. "upstream_of" says which river sites each point drains towards.
SITES_KALABAGH_AND_SUKKUR = ["kalabagh", "sukkur"]
POINTS = {
    "leh":          {"name": "Upper Indus near Leh (Ladakh)",             "latitude": 34.16, "longitude": 77.58, "upstream_of": SITES_KALABAGH_AND_SUKKUR},
    "skardu":       {"name": "Upper Indus near Skardu (Karakoram)",       "latitude": 35.30, "longitude": 75.63, "upstream_of": SITES_KALABAGH_AND_SUKKUR},
    "gilgit":       {"name": "Gilgit River basin near Gilgit",            "latitude": 35.92, "longitude": 74.31, "upstream_of": SITES_KALABAGH_AND_SUKKUR},
    "besham":       {"name": "Indus near Besham (above Tarbela)",         "latitude": 34.93, "longitude": 72.88, "upstream_of": SITES_KALABAGH_AND_SUKKUR},
    "chitral":      {"name": "Chitral / Kunar basin near Chitral",        "latitude": 35.85, "longitude": 71.79, "upstream_of": SITES_KALABAGH_AND_SUKKUR},
    "swat":         {"name": "Swat River basin near Mingora",             "latitude": 34.78, "longitude": 72.36, "upstream_of": SITES_KALABAGH_AND_SUKKUR},
    "kabul":        {"name": "Kabul River basin near Kabul (Afghanistan)", "latitude": 34.53, "longitude": 69.17, "upstream_of": SITES_KALABAGH_AND_SUKKUR},
    "kalabagh":     {"name": "Indus near Kalabagh",                       "latitude": 32.96, "longitude": 71.55, "upstream_of": SITES_KALABAGH_AND_SUKKUR},
    "muzaffarabad": {"name": "Jhelum basin near Muzaffarabad",            "latitude": 34.37, "longitude": 73.47, "upstream_of": ["sukkur"]},
    "jammu":        {"name": "Chenab basin near Jammu",                   "latitude": 32.73, "longitude": 74.86, "upstream_of": ["sukkur"]},
    "lahore":       {"name": "Ravi plains near Lahore",                   "latitude": 31.55, "longitude": 74.34, "upstream_of": ["sukkur"]},
    "sukkur":       {"name": "Indus near Sukkur",                         "latitude": 27.68, "longitude": 68.85, "upstream_of": ["sukkur"]},
}

REQUEST_TIMEOUT_SECONDS = 120
MAX_ATTEMPTS = 3
PAUSE_BETWEEN_POINTS_SECONDS = 3  # be polite to the free API


# ---------------------------------------------------------------------------
# Functions
# ---------------------------------------------------------------------------

def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download ERA5 daily weather from Open-Meteo (raw / Bronze layer).")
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


class DailyLimitReached(Exception):
    """Raised when Open-Meteo says the free usage limit is used up."""


def download_weather(point: dict, start: date, end: date) -> tuple[dict, str]:
    """
    Request daily weather for one point. Retries network and server errors.
    A 429 (too many requests) for the minute limit is waited out; for the
    hourly/daily limit we stop and tell the user to re-run later.
    """
    params = {
        "latitude": point["latitude"],
        "longitude": point["longitude"],
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "daily": ",".join(DAILY_VARIABLES),
        "models": WEATHER_MODEL,
        "timezone": TIMEZONE,
    }
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = requests.get(API_URL, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
        except requests.RequestException as error:
            print(f"  Attempt {attempt}/{MAX_ATTEMPTS} failed: {error}")
        else:
            if response.status_code == 200:
                return response.json(), response.url
            try:
                reason = response.json().get("reason", response.text)
            except ValueError:
                reason = response.text
            if response.status_code == 429:
                if "minute" in reason.lower() and attempt < MAX_ATTEMPTS:
                    print(f"  Minute limit reached, waiting 65 s: {reason}")
                    time.sleep(65)
                    continue
                raise DailyLimitReached(reason)
            if 400 <= response.status_code < 500:
                sys.exit(f"API rejected the request (HTTP {response.status_code}): {reason}")
            print(f"  Attempt {attempt}/{MAX_ATTEMPTS}: server error HTTP {response.status_code}: {reason}")
        if attempt < MAX_ATTEMPTS:
            time.sleep(5 * attempt)
    sys.exit("Download failed after all attempts. Check your internet connection and try again.")


def check_response(payload: dict, point_id: str, start: date, end: date) -> dict:
    """Confirm every requested variable came back with one value per day; summarise it."""
    daily = payload.get("daily") or {}
    dates = daily.get("time", [])
    expected_days = (end - start).days + 1
    if len(dates) != expected_days:
        sys.exit(f"[{point_id}] Expected {expected_days} days, got {len(dates)}.")

    summary = {"expected_days": expected_days, "returned_days": len(dates),
               "first_date": dates[0], "last_date": dates[-1], "variables": {}}
    for variable in DAILY_VARIABLES:
        values = daily.get(variable)
        if values is None or len(values) != len(dates):
            sys.exit(f"[{point_id}] Variable {variable} is missing or has the wrong length.")
        valid = [v for v in values if v is not None]
        summary["variables"][variable] = {
            "unit": payload.get("daily_units", {}).get(variable),
            "missing": len(values) - len(valid),
            "min": round(min(valid), 3) if valid else None,
            "mean": round(sum(valid) / len(valid), 3) if valid else None,
            "max": round(max(valid), 3) if valid else None,
        }
    return summary


def save_raw(payload: dict, request_url: str, point_id: str, point: dict,
             start: date, end: date, summary: dict, raw_path: Path, meta_path: Path) -> None:
    """Save the exact API response and a metadata file describing it."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    raw_bytes = json.dumps(payload).encode("utf-8")
    raw_path.write_bytes(raw_bytes)
    metadata = {
        "dataset": "weather_daily",
        "data_type": "modelled_reanalysis",
        "is_observed_station_data": False,
        "source": "ECMWF ERA5 via Open-Meteo Historical Weather API",
        "weather_model": WEATHER_MODEL,
        "source_documentation": "https://open-meteo.com/en/docs/historical-weather-api",
        "request_url": request_url,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "point_id": point_id,
        "point_name": point["name"],
        "upstream_of": point["upstream_of"],
        "requested_latitude": point["latitude"],
        "requested_longitude": point["longitude"],
        "grid_cell_latitude": payload.get("latitude"),
        "grid_cell_longitude": payload.get("longitude"),
        "grid_cell_elevation_m": payload.get("elevation"),
        "timezone": TIMEZONE,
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

    print("Source: ECMWF ERA5 via Open-Meteo (MODELLED reanalysis, not weather-station data)")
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

        print(f"[{point_id}] {point['name']}")
        try:
            payload, request_url = download_weather(point, start, end)
        except DailyLimitReached as reason:
            print(f"\nOpen-Meteo free usage limit reached: {reason}")
            print("Files downloaded so far are saved. Run the same command again later to continue.")
            sys.exit(1)

        summary = check_response(payload, point_id, start, end)
        save_raw(payload, request_url, point_id, point, start, end, summary, raw_path, meta_path)
        downloaded += 1

        variables = summary["variables"]
        rain = variables["precipitation_sum"]
        temperature = variables["temperature_2m_mean"]
        print(f"  Grid cell : {payload.get('latitude')}, {payload.get('longitude')}  elevation {payload.get('elevation')} m")
        print(f"  Days      : {summary['returned_days']}, missing values: "
              + ", ".join(f"{name.split('_')[0]}={v['missing']}" for name, v in variables.items() if v["missing"]) or "none")
        print(f"  Precip    : mean {rain['mean']} mm/day, max {rain['max']} mm/day")
        print(f"  Temp mean : min {temperature['min']}, mean {temperature['mean']}, max {temperature['max']} °C")
        print(f"  Saved     : {raw_path.relative_to(PROJECT_ROOT)}\n")

        if index < len(point_ids) - 1:
            time.sleep(PAUSE_BETWEEN_POINTS_SECONDS)

    print(f"Done. Downloaded {downloaded}, skipped {skipped} (already present).")


if __name__ == "__main__":
    main()
