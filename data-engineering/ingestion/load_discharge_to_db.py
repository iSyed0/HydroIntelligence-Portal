"""
HydroAI - Load raw GloFAS discharge into PostgreSQL
===================================================

Reads the files saved by fetch_glofas_discharge.py (data/raw/glofas/) and loads
them into the PostgreSQL database named in .env (POSTGRES_DB, default "hydro").

What it does
------------
1. Creates the database if it does not exist yet.
2. Creates two tables if they do not exist:
     stations         - one row per site (name, coordinates, grid cell used)
     discharge_daily  - one row per site per day (discharge in m3/s)
3. Checks each raw file against the SHA-256 checksum in its .meta.json, so we
   never load a file that was changed after download.
4. Inserts the rows. Running the script again updates existing rows instead of
   creating duplicates.

The values are loaded exactly as downloaded (no cleaning yet - that is Stage 2).
Every row carries the data_type and source of its file:
  'modelled_reanalysis'   GloFAS consolidated reanalysis (training and testing)
  'modelled_operational'  GloFAS operational values for recent days (live input only)
and records which raw file it came from, so it can never be mistaken for gauge observations.
Days the API left empty (e.g. after the end of the consolidated reanalysis) are skipped.

Rows from files no longer in data/raw/glofas/ (e.g. superseded downloads moved to
data/raw/glofas/superseded/) are removed, so the table always matches the raw files.

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/load_discharge_to_db.py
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
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "glofas"

# Table definitions. "IF NOT EXISTS" makes the script safe to run repeatedly.
CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS stations (
    station_id           TEXT PRIMARY KEY,
    name                 TEXT NOT NULL,
    latitude             DOUBLE PRECISION NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude            DOUBLE PRECISION NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    grid_cell_latitude   DOUBLE PRECISION,
    grid_cell_longitude  DOUBLE PRECISION,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS discharge_daily (
    station_id       TEXT NOT NULL REFERENCES stations (station_id),
    obs_date         DATE NOT NULL,
    discharge_m3s    DOUBLE PRECISION CHECK (discharge_m3s >= 0),
    data_type        TEXT NOT NULL,
    source           TEXT NOT NULL,
    raw_file         TEXT NOT NULL,
    raw_file_sha256  TEXT NOT NULL,
    loaded_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (station_id, obs_date, source)
);

-- PostGIS map point for each station (added after PostGIS was installed).
CREATE EXTENSION IF NOT EXISTS postgis;
ALTER TABLE stations ADD COLUMN IF NOT EXISTS geom geometry(Point, 4326);
CREATE INDEX IF NOT EXISTS stations_geom_idx ON stations USING GIST (geom);

-- Allowed data types (re-created so older databases get the new 'modelled_operational').
ALTER TABLE discharge_daily DROP CONSTRAINT IF EXISTS discharge_daily_data_type_check;
ALTER TABLE discharge_daily ADD CONSTRAINT discharge_daily_data_type_check
    CHECK (data_type IN ('modelled_reanalysis', 'modelled_operational', 'observed_gauge'));
"""

UPSERT_STATION_SQL = text("""
INSERT INTO stations (station_id, name, latitude, longitude, grid_cell_latitude, grid_cell_longitude, geom)
VALUES (:station_id, :name, :latitude, :longitude, :grid_cell_latitude, :grid_cell_longitude,
        ST_SetSRID(ST_MakePoint(:longitude, :latitude), 4326))
ON CONFLICT (station_id) DO UPDATE SET
    name = EXCLUDED.name,
    latitude = EXCLUDED.latitude,
    longitude = EXCLUDED.longitude,
    grid_cell_latitude = EXCLUDED.grid_cell_latitude,
    grid_cell_longitude = EXCLUDED.grid_cell_longitude,
    geom = EXCLUDED.geom
""")

UPSERT_DISCHARGE_SQL = text("""
INSERT INTO discharge_daily (station_id, obs_date, discharge_m3s, data_type, source, raw_file, raw_file_sha256)
VALUES (:station_id, :obs_date, :discharge_m3s, :data_type, :source, :raw_file, :raw_file_sha256)
ON CONFLICT (station_id, obs_date, source) DO UPDATE SET
    discharge_m3s = EXCLUDED.discharge_m3s,
    data_type = EXCLUDED.data_type,
    raw_file = EXCLUDED.raw_file,
    raw_file_sha256 = EXCLUDED.raw_file_sha256,
    loaded_at = now()
""")


def read_settings() -> dict:
    """Read connection settings from .env. Stop with a clear message if the password is missing."""
    load_dotenv(PROJECT_ROOT / ".env")
    settings = {
        "host": os.getenv("POSTGRES_HOST", "localhost"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "user": os.getenv("POSTGRES_USER", "postgres"),
        "password": os.getenv("POSTGRES_PASSWORD", ""),
        "database": os.getenv("POSTGRES_DB", "hydro"),
    }
    if not settings["password"] or settings["password"] == "PUT_YOUR_PASSWORD_HERE":
        sys.exit("No database password set. Open HydroAI\\.env and set POSTGRES_PASSWORD.")
    return settings


def make_url(settings: dict, database: str) -> URL:
    """Build a connection URL. URL.create handles special characters in the password safely."""
    return URL.create("postgresql+psycopg", username=settings["user"], password=settings["password"],
                      host=settings["host"], port=settings["port"], database=database)


def ensure_database_exists(settings: dict) -> None:
    """Connect to the built-in 'postgres' database and create our database if it is missing."""
    # CREATE DATABASE cannot run inside a transaction, hence AUTOCOMMIT.
    admin_engine = create_engine(make_url(settings, "postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as connection:
            exists = connection.execute(text("SELECT 1 FROM pg_database WHERE datname = :name"),
                                        {"name": settings["database"]}).scalar()
            if exists:
                print(f"Database '{settings['database']}' already exists.")
            else:
                # Database names cannot be bound as parameters; quote it as an identifier instead.
                quoted_name = connection.dialect.identifier_preparer.quote(settings["database"])
                connection.execute(text(f"CREATE DATABASE {quoted_name}"))
                print(f"Created database '{settings['database']}'.")
    except OperationalError as error:
        sys.exit(f"Could not connect to PostgreSQL: {error.orig}")
    finally:
        admin_engine.dispose()


def load_site(connection, meta_path: Path) -> int:
    """Verify one raw file against its checksum, then insert its station and daily rows."""
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    raw_path = meta_path.with_name(metadata["raw_file"])
    raw_bytes = raw_path.read_bytes()

    if hashlib.sha256(raw_bytes).hexdigest() != metadata["raw_file_sha256"]:
        sys.exit(f"{raw_path.name} does not match its checksum - it changed after download. Re-download it.")

    payload = json.loads(raw_bytes)
    dates = payload["daily"]["time"]
    field = metadata.get("summary", {}).get("field", "river_discharge")   # river_discharge_<model> in newer files
    values = payload["daily"][field]

    connection.execute(UPSERT_STATION_SQL, {
        "station_id": metadata["site_id"],
        "name": metadata["site_name"],
        "latitude": metadata["requested_latitude"],
        "longitude": metadata["requested_longitude"],
        "grid_cell_latitude": metadata["grid_cell_latitude"],
        "grid_cell_longitude": metadata["grid_cell_longitude"],
    })

    rows = [
        {
            "station_id": metadata["site_id"],
            "obs_date": day,
            "discharge_m3s": value,
            "data_type": metadata["data_type"],
            "source": metadata["source"],
            "raw_file": raw_path.name,
            "raw_file_sha256": metadata["raw_file_sha256"],
        }
        for day, value in zip(dates, values)
        if value is not None   # empty day = not produced by this product; skip it
    ]
    connection.execute(UPSERT_DISCHARGE_SQL, rows)  # a list of dicts = one batched insert
    return len(rows)


def main() -> None:
    settings = read_settings()
    meta_files = sorted(RAW_DIR.glob("*.meta.json"))
    if not meta_files:
        sys.exit(f"No raw files found in {RAW_DIR}. Run fetch_glofas_discharge.py first.")

    ensure_database_exists(settings)
    engine = create_engine(make_url(settings, settings["database"]))

    # engine.begin() = one transaction: either everything loads, or nothing does.
    with engine.begin() as connection:
        connection.execute(text(CREATE_TABLES_SQL))
        current_files = []
        for meta_path in meta_files:
            count = load_site(connection, meta_path)
            current_files.append(meta_path.name.replace(".meta.json", ".json"))
            print(f"Loaded {count} rows from {current_files[-1]}")
        removed = connection.execute(text("DELETE FROM discharge_daily WHERE raw_file <> ALL(:files)"),
                                     {"files": current_files}).rowcount
        if removed:
            print(f"Removed {removed} rows that came from files no longer in {RAW_DIR.name}/ (superseded downloads)")

    # Read back what is now in the database, as proof the load worked.
    with engine.connect() as connection:
        summary = connection.execute(text("""
            SELECT station_id, data_type, COUNT(*) AS days, MIN(obs_date) AS first_day, MAX(obs_date) AS last_day,
                   ROUND(AVG(discharge_m3s)::numeric, 2) AS mean_m3s
            FROM discharge_daily GROUP BY station_id, data_type ORDER BY station_id, first_day
        """)).all()
    engine.dispose()

    print("\nIn database now:")
    for row in summary:
        print(f"  {row.station_id:10} {row.data_type:21} {row.days:6} days  {row.first_day} to {row.last_day}  mean {row.mean_m3s} m3/s")


if __name__ == "__main__":
    main()
