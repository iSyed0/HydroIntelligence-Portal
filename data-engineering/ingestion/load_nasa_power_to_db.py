"""
HydroAI - Load raw NASA POWER data into PostgreSQL
==================================================

Reads the files saved by fetch_nasa_power.py (data/raw/nasa_power/) and loads them
into the table nasa_power_daily in the database named in .env.

- Uses the same 12 points as the Open-Meteo weather data (table weather_points),
  so load_weather_to_db.py must have been run first.
- NASA's fill value -999 is stored as NULL (missing).
- Checks every raw file against its SHA-256 checksum before loading.
- Re-runnable: existing rows are updated, never duplicated. One transaction.

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/load_nasa_power_to_db.py
"""

import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "nasa_power"
FILL_VALUE = -999.0

# NASA parameter -> database column (column names include the unit).
PARAMETER_TO_COLUMN = {
    "PRECTOTCORR": "precipitation_mm",
    "T2M": "temp_mean_c",
    "T2M_MAX": "temp_max_c",
    "T2M_MIN": "temp_min_c",
    "GWETTOP": "soil_wetness_surface",
    "GWETROOT": "soil_wetness_root",
    "SNODP": "snow_depth_cm",
    "EVPTRNS": "evapotranspiration_mj_m2",
}
COLUMNS = list(PARAMETER_TO_COLUMN.values())

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS nasa_power_daily (
    point_id                  TEXT NOT NULL REFERENCES weather_points (point_id),
    obs_date                  DATE NOT NULL,          -- local solar time day (see time_standard)
    precipitation_mm          DOUBLE PRECISION CHECK (precipitation_mm >= 0),
    temp_mean_c               DOUBLE PRECISION CHECK (temp_mean_c BETWEEN -80 AND 60),
    temp_max_c                DOUBLE PRECISION CHECK (temp_max_c BETWEEN -80 AND 60),
    temp_min_c                DOUBLE PRECISION CHECK (temp_min_c BETWEEN -80 AND 60),
    soil_wetness_surface      DOUBLE PRECISION CHECK (soil_wetness_surface BETWEEN 0 AND 1),
    soil_wetness_root         DOUBLE PRECISION CHECK (soil_wetness_root BETWEEN 0 AND 1),
    snow_depth_cm             DOUBLE PRECISION CHECK (snow_depth_cm >= 0),
    evapotranspiration_mj_m2  DOUBLE PRECISION,
    time_standard             TEXT NOT NULL,
    data_type                 TEXT NOT NULL CHECK (data_type IN ('modelled_reanalysis', 'observed_station')),
    source                    TEXT NOT NULL,
    raw_file                  TEXT NOT NULL,
    raw_file_sha256           TEXT NOT NULL,
    loaded_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (point_id, obs_date)
);
CREATE INDEX IF NOT EXISTS nasa_power_daily_date_idx ON nasa_power_daily (obs_date);
"""

UPSERT_SQL = text(f"""
INSERT INTO nasa_power_daily (point_id, obs_date, {", ".join(COLUMNS)},
                              time_standard, data_type, source, raw_file, raw_file_sha256)
VALUES (:point_id, :obs_date, {", ".join(":" + c for c in COLUMNS)},
        :time_standard, :data_type, :source, :raw_file, :raw_file_sha256)
ON CONFLICT (point_id, obs_date) DO UPDATE SET
    {", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS)},
    time_standard = EXCLUDED.time_standard,
    data_type = EXCLUDED.data_type,
    source = EXCLUDED.source,
    raw_file = EXCLUDED.raw_file,
    raw_file_sha256 = EXCLUDED.raw_file_sha256,
    loaded_at = now()
""")


def connect():
    load_dotenv(PROJECT_ROOT / ".env")
    password = os.getenv("POSTGRES_PASSWORD", "")
    if not password or password == "PUT_YOUR_PASSWORD_HERE":
        sys.exit("No database password set. Open HydroAI\\.env and set POSTGRES_PASSWORD.")
    return create_engine(URL.create(
        "postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "postgres"), password=password,
        host=os.getenv("POSTGRES_HOST", "localhost"), port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "hydro"),
    ))


def load_point(connection, meta_path: Path, known_points: set) -> int:
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    if metadata["point_id"] not in known_points:
        sys.exit(f"Point '{metadata['point_id']}' is not in weather_points. Run load_weather_to_db.py first.")

    raw_path = meta_path.with_name(metadata["raw_file"])
    raw_bytes = raw_path.read_bytes()
    if hashlib.sha256(raw_bytes).hexdigest() != metadata["raw_file_sha256"]:
        sys.exit(f"{raw_path.name} does not match its checksum - it changed after download. Re-download it.")

    parameters = json.loads(raw_bytes)["properties"]["parameter"]
    rows = []
    for day_key in sorted(parameters["PRECTOTCORR"]):  # keys look like "19970101"
        row = {
            "point_id": metadata["point_id"],
            "obs_date": datetime.strptime(day_key, "%Y%m%d").date(),
            "time_standard": metadata["time_standard"],
            "data_type": metadata["data_type"],
            "source": metadata["source"],
            "raw_file": raw_path.name,
            "raw_file_sha256": metadata["raw_file_sha256"],
        }
        for parameter, column in PARAMETER_TO_COLUMN.items():
            value = parameters[parameter][day_key]
            row[column] = None if value == FILL_VALUE else value  # -999 means missing
        if all(row[column] is None for column in PARAMETER_TO_COLUMN.values()):
            continue  # whole day empty = not published yet (recent days); skip rather than store a blank row
        rows.append(row)

    connection.execute(UPSERT_SQL, rows)
    return len(rows)


def main() -> None:
    meta_files = sorted(RAW_DIR.glob("*.meta.json"))
    if not meta_files:
        sys.exit(f"No NASA POWER files in {RAW_DIR}. Run fetch_nasa_power.py first.")

    engine = connect()
    try:
        with engine.begin() as connection:
            known_points = set(connection.execute(text("SELECT point_id FROM weather_points")).scalars())
            connection.execute(text(CREATE_TABLE_SQL))
            for meta_path in meta_files:
                count = load_point(connection, meta_path, known_points)
                print(f"Loaded {count} rows from {meta_path.name.replace('.meta.json', '.json')}")

        with engine.connect() as connection:
            summary = connection.execute(text("""
                SELECT point_id, COUNT(*) AS days, MIN(obs_date) AS first_day, MAX(obs_date) AS last_day,
                       ROUND(AVG(precipitation_mm)::numeric * 365.25) AS precip_mm_per_year,
                       ROUND(AVG(temp_mean_c)::numeric, 1) AS mean_temp_c,
                       ROUND(MAX(snow_depth_cm)::numeric) AS max_snow_cm,
                       COUNT(*) * 8 - (COUNT(precipitation_mm) + COUNT(temp_mean_c) + COUNT(temp_max_c)
                         + COUNT(temp_min_c) + COUNT(soil_wetness_surface) + COUNT(soil_wetness_root)
                         + COUNT(snow_depth_cm) + COUNT(evapotranspiration_mj_m2)) AS null_values
                FROM nasa_power_daily GROUP BY point_id ORDER BY point_id
            """)).all()
    except OperationalError as error:
        sys.exit(f"Database error: {error.orig}")
    finally:
        engine.dispose()

    print("\nIn database now (nasa_power_daily):")
    for row in summary:
        print(f"  {row.point_id:13} {row.days} days  {row.first_day} to {row.last_day}  "
              f"~{row.precip_mm_per_year} mm/year  mean {row.mean_temp_c} °C  "
              f"max snow {row.max_snow_cm} cm  nulls: {row.null_values}")


if __name__ == "__main__":
    main()
