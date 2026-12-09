"""
HydroAI - Load raw Open-Meteo (ERA5) weather into PostgreSQL
============================================================

Reads the files saved by fetch_openmeteo_weather.py (data/raw/open_meteo_weather/)
and loads them into the database named in .env (POSTGRES_DB, default "hydro").

Tables (created if missing)
---------------------------
weather_points  - one row per sample point: name, coordinates, the ERA5 grid cell
                  actually used, its elevation, which river sites it is upstream of,
                  and a PostGIS point (geom) for maps and spatial queries.
weather_daily   - one row per point per day: precipitation, snowfall, temperature,
                  evapotranspiration, soil moisture.

Like the discharge loader, it:
- checks each raw file against the SHA-256 checksum in its .meta.json,
- loads values exactly as downloaded (no cleaning - that is Stage 2),
- labels every row 'modelled_reanalysis' and records the raw file it came from,
- can be re-run safely: existing rows are updated, never duplicated,
- runs in one transaction: either every file loads, or none does.

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/load_weather_to_db.py
"""

import hashlib
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "open_meteo_weather"

# API variable name -> database column name (the column name includes the unit).
VARIABLE_TO_COLUMN = {
    "precipitation_sum": "precipitation_mm",
    "snowfall_sum": "snowfall_cm",
    "temperature_2m_mean": "temp_mean_c",
    "temperature_2m_max": "temp_max_c",
    "temperature_2m_min": "temp_min_c",
    "et0_fao_evapotranspiration": "et0_mm",
    "soil_moisture_0_to_7cm_mean": "soil_moisture_0_7cm",
    "soil_moisture_7_to_28cm_mean": "soil_moisture_7_28cm",
}

CREATE_TABLES_SQL = """
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS weather_points (
    point_id               TEXT PRIMARY KEY,
    name                   TEXT NOT NULL,
    latitude               DOUBLE PRECISION NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude              DOUBLE PRECISION NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    grid_cell_latitude     DOUBLE PRECISION,
    grid_cell_longitude    DOUBLE PRECISION,
    grid_cell_elevation_m  DOUBLE PRECISION,
    upstream_of            TEXT[] NOT NULL,
    geom                   geometry(Point, 4326),   -- WGS84 longitude/latitude
    created_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS weather_daily (
    point_id             TEXT NOT NULL REFERENCES weather_points (point_id),
    obs_date             DATE NOT NULL,
    precipitation_mm     DOUBLE PRECISION CHECK (precipitation_mm >= 0),
    snowfall_cm          DOUBLE PRECISION CHECK (snowfall_cm >= 0),
    temp_mean_c          DOUBLE PRECISION CHECK (temp_mean_c BETWEEN -80 AND 60),
    temp_max_c           DOUBLE PRECISION CHECK (temp_max_c BETWEEN -80 AND 60),
    temp_min_c           DOUBLE PRECISION CHECK (temp_min_c BETWEEN -80 AND 60),
    et0_mm               DOUBLE PRECISION CHECK (et0_mm >= 0),
    soil_moisture_0_7cm  DOUBLE PRECISION CHECK (soil_moisture_0_7cm BETWEEN 0 AND 1),
    soil_moisture_7_28cm DOUBLE PRECISION CHECK (soil_moisture_7_28cm BETWEEN 0 AND 1),
    data_type            TEXT NOT NULL CHECK (data_type IN ('modelled_reanalysis', 'observed_station')),
    source               TEXT NOT NULL,
    weather_model        TEXT NOT NULL,
    raw_file             TEXT NOT NULL,
    raw_file_sha256      TEXT NOT NULL,
    loaded_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (point_id, obs_date, source)
);

CREATE INDEX IF NOT EXISTS weather_points_geom_idx ON weather_points USING GIST (geom);
CREATE INDEX IF NOT EXISTS weather_daily_date_idx ON weather_daily (obs_date);
"""

UPSERT_POINT_SQL = text("""
INSERT INTO weather_points (point_id, name, latitude, longitude, grid_cell_latitude,
                            grid_cell_longitude, grid_cell_elevation_m, upstream_of, geom)
VALUES (:point_id, :name, :latitude, :longitude, :grid_cell_latitude, :grid_cell_longitude,
        :grid_cell_elevation_m, :upstream_of, ST_SetSRID(ST_MakePoint(:longitude, :latitude), 4326))
ON CONFLICT (point_id) DO UPDATE SET
    name = EXCLUDED.name,
    latitude = EXCLUDED.latitude,
    longitude = EXCLUDED.longitude,
    grid_cell_latitude = EXCLUDED.grid_cell_latitude,
    grid_cell_longitude = EXCLUDED.grid_cell_longitude,
    grid_cell_elevation_m = EXCLUDED.grid_cell_elevation_m,
    upstream_of = EXCLUDED.upstream_of,
    geom = EXCLUDED.geom
""")

_COLUMNS = list(VARIABLE_TO_COLUMN.values())
UPSERT_DAILY_SQL = text(f"""
INSERT INTO weather_daily (point_id, obs_date, {", ".join(_COLUMNS)},
                           data_type, source, weather_model, raw_file, raw_file_sha256)
VALUES (:point_id, :obs_date, {", ".join(":" + c for c in _COLUMNS)},
        :data_type, :source, :weather_model, :raw_file, :raw_file_sha256)
ON CONFLICT (point_id, obs_date, source) DO UPDATE SET
    {", ".join(f"{c} = EXCLUDED.{c}" for c in _COLUMNS)},
    data_type = EXCLUDED.data_type,
    weather_model = EXCLUDED.weather_model,
    raw_file = EXCLUDED.raw_file,
    raw_file_sha256 = EXCLUDED.raw_file_sha256,
    loaded_at = now()
""")


def connect():
    """Create a database engine from the settings in .env."""
    load_dotenv(PROJECT_ROOT / ".env")
    password = os.getenv("POSTGRES_PASSWORD", "")
    if not password or password == "PUT_YOUR_PASSWORD_HERE":
        sys.exit("No database password set. Open HydroAI\\.env and set POSTGRES_PASSWORD.")
    url = URL.create(
        "postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "postgres"),
        password=password,
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "hydro"),
    )
    return create_engine(url)


def load_point(connection, meta_path: Path) -> int:
    """Verify one raw file against its checksum, then insert its point and daily rows."""
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    raw_path = meta_path.with_name(metadata["raw_file"])
    raw_bytes = raw_path.read_bytes()
    if hashlib.sha256(raw_bytes).hexdigest() != metadata["raw_file_sha256"]:
        sys.exit(f"{raw_path.name} does not match its checksum - it changed after download. Re-download it.")

    daily = json.loads(raw_bytes)["daily"]
    missing_variables = [v for v in VARIABLE_TO_COLUMN if v not in daily]
    if missing_variables:
        sys.exit(f"{raw_path.name} is missing variables: {missing_variables}")

    connection.execute(UPSERT_POINT_SQL, {
        "point_id": metadata["point_id"],
        "name": metadata["point_name"],
        "latitude": metadata["requested_latitude"],
        "longitude": metadata["requested_longitude"],
        "grid_cell_latitude": metadata["grid_cell_latitude"],
        "grid_cell_longitude": metadata["grid_cell_longitude"],
        "grid_cell_elevation_m": metadata["grid_cell_elevation_m"],
        "upstream_of": metadata["upstream_of"],
    })

    rows = []
    for index, day in enumerate(daily["time"]):
        row = {
            "point_id": metadata["point_id"],
            "obs_date": day,
            "data_type": metadata["data_type"],
            "source": metadata["source"],
            "weather_model": metadata["weather_model"],
            "raw_file": raw_path.name,
            "raw_file_sha256": metadata["raw_file_sha256"],
        }
        for variable, column in VARIABLE_TO_COLUMN.items():
            row[column] = daily[variable][index]  # None (missing) is stored as NULL
        if all(row[column] is None for column in VARIABLE_TO_COLUMN.values()):
            continue  # whole day empty = not published yet (recent days); skip rather than store a blank row
        rows.append(row)

    connection.execute(UPSERT_DAILY_SQL, rows)
    return len(rows)


def main() -> None:
    meta_files = sorted(RAW_DIR.glob("*.meta.json"))
    if not meta_files:
        sys.exit(f"No raw weather files in {RAW_DIR}. Run fetch_openmeteo_weather.py first.")

    engine = connect()
    try:
        with engine.begin() as connection:
            connection.execute(text(CREATE_TABLES_SQL))
            for meta_path in meta_files:
                count = load_point(connection, meta_path)
                print(f"Loaded {count} rows from {meta_path.name.replace('.meta.json', '.json')}")

        with engine.connect() as connection:
            summary = connection.execute(text("""
                SELECT point_id, COUNT(*) AS days, MIN(obs_date) AS first_day, MAX(obs_date) AS last_day,
                       ROUND(AVG(precipitation_mm)::numeric * 365.25) AS precip_mm_per_year,
                       ROUND(AVG(temp_mean_c)::numeric, 1) AS mean_temp_c,
                       COUNT(*) - COUNT(precipitation_mm) AS null_precip
                FROM weather_daily GROUP BY point_id ORDER BY point_id
            """)).all()
    except OperationalError as error:
        sys.exit(f"Database error: {error.orig}")
    finally:
        engine.dispose()

    print("\nIn database now:")
    for row in summary:
        print(f"  {row.point_id:13} {row.days} days  {row.first_day} to {row.last_day}  "
              f"~{row.precip_mm_per_year} mm/year  mean {row.mean_temp_c} °C  null precip: {row.null_precip}")


if __name__ == "__main__":
    main()
