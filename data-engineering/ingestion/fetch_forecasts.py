"""
HydroAI - download today's FORECAST inputs (for the live "tomorrow" forecast)
=============================================================================

Two products, both via Open-Meteo, both stored as FORECASTS - never mixed with the
reanalysis (ERA5) or operational (GloFAS) tables the models were trained and scored on:

1. ECMWF IFS weather forecast (0.25 degree), same daily variables as ERA5, for the same
   12 weather points. Requested with past_days, so it also covers the ~5 recent days that
   ERA5 has not published yet.                                -> public.weather_forecast_daily
   data_type: modelled_forecast

2. GloFAS v4 river-discharge forecast at Kalabagh and Sukkur (the days after the last
   operational value). Shown next to HydroAI's forecast as an independent comparison; it is
   NOT an input to HydroAI's models.                          -> public.discharge_forecast_daily
   data_type: modelled_forecast

Raw responses are kept unchanged (Bronze): data/raw/forecasts/<run_date>/*.json + .meta.json.
Each run replaces only its own run date in the tables, so older runs stay for checking.

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/fetch_forecasts.py              # download + load today's run
python data-engineering/ingestion/fetch_forecasts.py --no-download  # reload today's files
"""

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import requests
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_ROOT = PROJECT_ROOT / "data" / "raw" / "forecasts"

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_MODEL = "ecmwf_ifs025"
PAST_DAYS = 14          # covers the days ERA5 has not published yet (normally ~5)
FORECAST_DAYS = 3       # today, tomorrow, the day after
# Open-Meteo daily variable -> column name used in the ERA5 tables (same units).
WEATHER_VARIABLES = {
    "precipitation_sum": "precipitation_mm",
    "snowfall_sum": "snowfall_cm",
    "temperature_2m_mean": "temp_mean_c",
    "temperature_2m_max": "temp_max_c",
    "temperature_2m_min": "temp_min_c",
    "et0_fao_evapotranspiration": "et0_mm",
    "soil_moisture_0_to_7cm_mean": "soil_moisture_0_7cm",
    "soil_moisture_7_to_28cm_mean": "soil_moisture_7_28cm",
}

FLOOD_URL = "https://flood-api.open-meteo.com/v1/flood"
FLOOD_MODEL = "seamless_v4"
FLOOD_DAYS = 7
FLOOD_PAST_DAYS = 3      # also the last few days, so every step of the live forecast has a GloFAS value beside it
# Same grid cells as fetch_glofas_discharge.py, so forecast and operational values line up.
GLOFAS_SITES = {"kalabagh": (32.96, 71.55), "sukkur": (27.68, 68.85)}


def connect():
    load_dotenv(PROJECT_ROOT / ".env")
    password = os.getenv("POSTGRES_PASSWORD", "")
    if not password or password == "PUT_YOUR_PASSWORD_HERE":
        sys.exit("No database password set. Open HydroAI\\.env and set POSTGRES_PASSWORD.")
    return create_engine(URL.create(
        "postgresql+psycopg", username=os.getenv("POSTGRES_USER", "postgres"), password=password,
        host=os.getenv("POSTGRES_HOST", "localhost"), port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "hydro")))


def get_json(url: str, params: dict) -> tuple[dict, str]:
    """GET with a few retries for network and server errors."""
    for attempt in range(4):
        try:
            response = requests.get(url, params=params, timeout=60)
            if response.status_code == 429:
                sys.exit("Open-Meteo daily request limit reached - run again later.")
            response.raise_for_status()
            return response.json(), response.url
        except requests.RequestException as error:
            if attempt == 3:
                raise SystemExit(f"Download failed: {error}")
            time.sleep(5 * (attempt + 1))
    raise AssertionError("unreachable")


def save_raw(folder: Path, name: str, payload: dict, url: str, description: dict) -> None:
    raw = json.dumps(payload).encode("utf-8")
    (folder / f"{name}.json").write_bytes(raw)
    meta = {**description, "request_url": url, "downloaded_at": datetime.now(timezone.utc).isoformat(),
            "raw_file": f"{name}.json", "raw_file_sha256": hashlib.sha256(raw).hexdigest(),
            "data_type": "modelled_forecast"}
    (folder / f"{name}.meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def download(engine, run_date: date) -> None:
    folder = RAW_ROOT / run_date.isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    with engine.connect() as connection:
        points = connection.execute(text("SELECT point_id, latitude, longitude FROM public.weather_points ORDER BY point_id")).all()
    for point_id, lat, lon in points:
        payload, url = get_json(WEATHER_URL, {
            "latitude": lat, "longitude": lon, "daily": ",".join(WEATHER_VARIABLES), "models": WEATHER_MODEL,
            "timezone": "GMT", "past_days": PAST_DAYS, "forecast_days": FORECAST_DAYS})
        save_raw(folder, f"weather_{point_id}", payload, url, {
            "dataset": "weather_forecast_daily", "point_id": point_id, "model": WEATHER_MODEL,
            "source": "ECMWF IFS 0.25 deg forecast via Open-Meteo Forecast API",
            "source_documentation": "https://open-meteo.com/en/docs/ecmwf-api",
            "note": "Recent days are the forecast system's own short-range values, not ERA5 reanalysis."})
        print(f"  weather {point_id}: {len(payload['daily']['time'])} days")
    for site, (lat, lon) in GLOFAS_SITES.items():
        payload, url = get_json(FLOOD_URL, {
            "latitude": lat, "longitude": lon, "daily": "river_discharge", "models": FLOOD_MODEL,
            "past_days": FLOOD_PAST_DAYS, "forecast_days": FLOOD_DAYS})
        save_raw(folder, f"glofas_{site}", payload, url, {
            "dataset": "discharge_forecast_daily", "site_id": site, "model": FLOOD_MODEL,
            "source": "Copernicus GloFAS v4 forecast via Open-Meteo Flood API",
            "source_documentation": "https://open-meteo.com/en/docs/flood-api"})
        print(f"  GloFAS forecast {site}: {len(payload['daily']['time'])} days")


def load(engine, run_date: date) -> None:
    folder = RAW_ROOT / run_date.isoformat()
    if not folder.exists():
        sys.exit(f"No forecast files for {run_date} in {folder} - run without --no-download.")
    weather, flow = [], []
    for meta_path in sorted(folder.glob("*.meta.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        raw = (folder / meta["raw_file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != meta["raw_file_sha256"]:
            sys.exit(f"Checksum mismatch for {meta['raw_file']} - download again.")
        daily = json.loads(raw)["daily"]
        if meta["dataset"] == "weather_forecast_daily":
            frame = pd.DataFrame({"obs_date": daily["time"],
                                  **{col: daily.get(var) for var, col in WEATHER_VARIABLES.items()}})
            frame["location_id"] = meta["point_id"]
            weather.append(frame)
        else:
            flow.append(pd.DataFrame({"obs_date": daily["time"], "site_id": meta["site_id"],
                                      "discharge_m3s": daily["river_discharge"]}))
    common = {"run_date": run_date, "data_type": "modelled_forecast"}
    weather = pd.concat(weather).assign(**common, model=WEATHER_MODEL, source="ECMWF IFS 0.25 deg via Open-Meteo")
    flow = pd.concat(flow).assign(**common, model=FLOOD_MODEL, source="Copernicus GloFAS v4 forecast via Open-Meteo")
    weather = weather.dropna(subset=list(WEATHER_VARIABLES.values()), how="all")
    flow = flow.dropna(subset=["discharge_m3s"])
    for frame in (weather, flow):
        frame["obs_date"] = pd.to_datetime(frame["obs_date"]).dt.date

    with engine.begin() as connection:
        connection.execute(text(f"""CREATE TABLE IF NOT EXISTS public.weather_forecast_daily (
            run_date DATE NOT NULL, obs_date DATE NOT NULL, location_id TEXT NOT NULL,
            {", ".join(f"{c} DOUBLE PRECISION" for c in WEATHER_VARIABLES.values())},
            model TEXT, source TEXT, data_type TEXT NOT NULL, loaded_at TIMESTAMPTZ DEFAULT now(),
            PRIMARY KEY (run_date, location_id, obs_date))"""))
        connection.execute(text("""CREATE TABLE IF NOT EXISTS public.discharge_forecast_daily (
            run_date DATE NOT NULL, obs_date DATE NOT NULL, site_id TEXT NOT NULL, discharge_m3s DOUBLE PRECISION,
            model TEXT, source TEXT, data_type TEXT NOT NULL, loaded_at TIMESTAMPTZ DEFAULT now(),
            PRIMARY KEY (run_date, site_id, obs_date))"""))
        connection.execute(text("COMMENT ON TABLE public.weather_forecast_daily IS "
                                "'ECMWF IFS weather FORECAST (modelled_forecast) - fills the days ERA5 has not published; never used for training'"))
        connection.execute(text("COMMENT ON TABLE public.discharge_forecast_daily IS "
                                "'GloFAS discharge FORECAST (modelled_forecast) - comparison only, not a HydroAI model input'"))
        for table in ("weather_forecast_daily", "discharge_forecast_daily"):
            connection.execute(text(f"DELETE FROM public.{table} WHERE run_date = :d"), {"d": run_date})
        weather.to_sql("weather_forecast_daily", connection, schema="public", if_exists="append", index=False)
        flow.to_sql("discharge_forecast_daily", connection, schema="public", if_exists="append", index=False)
    print(f"Loaded run {run_date}: {len(weather):,} weather rows "
          f"({weather['obs_date'].min()} to {weather['obs_date'].max()}), {len(flow)} GloFAS forecast rows "
          f"({flow['obs_date'].min()} to {flow['obs_date'].max()})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Download and load today's forecast inputs.")
    parser.add_argument("--no-download", action="store_true", help="Reload today's files only.")
    args = parser.parse_args()
    run_date = datetime.now(timezone.utc).date()
    engine = connect()
    if not args.no_download:
        print(f"Downloading forecast run {run_date} ...")
        download(engine, run_date)
    load(engine, run_date)
    engine.dispose()


if __name__ == "__main__":
    main()
