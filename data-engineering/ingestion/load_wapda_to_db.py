"""
HydroAI - Load WAPDA observed river flows and reservoir levels into PostgreSQL
==============================================================================

Reads the WAPDA "River Flows and Levels" workbook downloaded by fetch_open_files.py
(data/raw/wapda/wapda_river_flows_and_levels.xls, sheet "GHRAPH") and loads the
OBSERVED daily values into the database.

These are real measurements reported by WAPDA - unlike GloFAS / ERA5 / NASA POWER,
which are model estimates. Every row is labelled data_type = 'observed_gauge'.

Workbook layout (sheet GHRAPH, header rows 0-3, data from row 6)
---------------------------------------------------------------
col 0  date
col 1  Indus at Tarbela  - reservoir level (feet)
col 2  Indus at Tarbela  - inflow  (1000 cusecs)
col 3  Indus at Tarbela  - outflow (1000 cusecs)
col 4  Kabul inflow at Nowshera     (1000 cusecs)
col 5  Jhelum at Mangla  - reservoir level (feet)
col 6  Jhelum at Mangla  - inflow  (1000 cusecs)
col 7  Jhelum at Mangla  - outflow (1000 cusecs)
col 8  Chenab inflow at Marala      (1000 cusecs)
col 9  System inflows, current year (1000 cusecs)
col 10, 11  "last year" and "average of last 10 years" - derived summaries, NOT loaded

Tables (created if missing)
---------------------------
gauge_sites       - WAPDA measurement sites, with an approximate PostGIS location
observed_daily    - one row per site, variable and day (long format), with the value
                    in its original unit AND converted to SI units (m3/s or m)

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/load_wapda_to_db.py
"""

import hashlib
import json
import os
import sys
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_FILE = PROJECT_ROOT / "data" / "raw" / "wapda" / "wapda_river_flows_and_levels.xls"
META_FILE = RAW_FILE.with_name(RAW_FILE.name + ".meta.json")
SHEET = "GHRAPH"
FIRST_DATA_ROW = 6

CUSEC_TO_M3S = 0.028316846592   # 1 cubic foot per second in m3/s (exact definition)
FEET_TO_M = 0.3048

# Locations are APPROXIMATE (taken from public maps) and only used for display on maps.
SITES = {
    "tarbela":  {"name": "Tarbela Dam, Indus River",          "latitude": 34.09, "longitude": 72.70, "river": "Indus"},
    "nowshera": {"name": "Kabul River at Nowshera",            "latitude": 34.01, "longitude": 71.98, "river": "Kabul"},
    "mangla":   {"name": "Mangla Dam, Jhelum River",           "latitude": 33.14, "longitude": 73.64, "river": "Jhelum"},
    "marala":   {"name": "Marala Headworks, Chenab River",     "latitude": 32.67, "longitude": 74.46, "river": "Chenab"},
    "system":   {"name": "Indus River System (total rim-station inflows)", "latitude": None, "longitude": None, "river": "Indus system"},
}

# column number -> (site, variable, original unit, factor to SI, SI unit)
COLUMNS = {
    1: ("tarbela", "reservoir_level", "ft", FEET_TO_M, "m"),
    2: ("tarbela", "inflow", "1000 cusecs", 1000 * CUSEC_TO_M3S, "m3/s"),
    3: ("tarbela", "outflow", "1000 cusecs", 1000 * CUSEC_TO_M3S, "m3/s"),
    4: ("nowshera", "inflow", "1000 cusecs", 1000 * CUSEC_TO_M3S, "m3/s"),
    5: ("mangla", "reservoir_level", "ft", FEET_TO_M, "m"),
    6: ("mangla", "inflow", "1000 cusecs", 1000 * CUSEC_TO_M3S, "m3/s"),
    7: ("mangla", "outflow", "1000 cusecs", 1000 * CUSEC_TO_M3S, "m3/s"),
    8: ("marala", "inflow", "1000 cusecs", 1000 * CUSEC_TO_M3S, "m3/s"),
    9: ("system", "inflow", "1000 cusecs", 1000 * CUSEC_TO_M3S, "m3/s"),
}

CREATE_TABLES_SQL = """
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS gauge_sites (
    site_id          TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    river            TEXT,
    operator         TEXT NOT NULL,
    location_note    TEXT,
    geom             geometry(Point, 4326),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS observed_daily (
    site_id          TEXT NOT NULL REFERENCES gauge_sites (site_id),
    variable         TEXT NOT NULL CHECK (variable IN ('inflow', 'outflow', 'reservoir_level')),
    obs_date         DATE NOT NULL,
    value            DOUBLE PRECISION NOT NULL,   -- SI units (see unit)
    unit             TEXT NOT NULL,
    value_original   DOUBLE PRECISION NOT NULL,   -- exactly as published
    unit_original    TEXT NOT NULL,
    data_type        TEXT NOT NULL CHECK (data_type IN ('observed_gauge')),
    source           TEXT NOT NULL,
    raw_file         TEXT NOT NULL,
    raw_file_sha256  TEXT NOT NULL,
    loaded_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id, variable, obs_date, source)
);
CREATE INDEX IF NOT EXISTS observed_daily_date_idx ON observed_daily (obs_date);
"""

UPSERT_SITE_SQL = text("""
INSERT INTO gauge_sites (site_id, name, river, operator, location_note, geom)
VALUES (:site_id, :name, :river, 'WAPDA', :location_note,
        CASE WHEN CAST(:latitude AS double precision) IS NULL THEN NULL
             ELSE ST_SetSRID(ST_MakePoint(CAST(:longitude AS double precision),
                                          CAST(:latitude AS double precision)), 4326) END)
ON CONFLICT (site_id) DO UPDATE SET
    name = EXCLUDED.name, river = EXCLUDED.river, location_note = EXCLUDED.location_note, geom = EXCLUDED.geom
""")

UPSERT_VALUE_SQL = text("""
INSERT INTO observed_daily (site_id, variable, obs_date, value, unit, value_original, unit_original,
                            data_type, source, raw_file, raw_file_sha256)
VALUES (:site_id, :variable, :obs_date, :value, :unit, :value_original, :unit_original,
        'observed_gauge', :source, :raw_file, :raw_file_sha256)
ON CONFLICT (site_id, variable, obs_date, source) DO UPDATE SET
    value = EXCLUDED.value, unit = EXCLUDED.unit,
    value_original = EXCLUDED.value_original, unit_original = EXCLUDED.unit_original,
    raw_file = EXCLUDED.raw_file, raw_file_sha256 = EXCLUDED.raw_file_sha256, loaded_at = now()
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


def check_layout(sheet: pd.DataFrame) -> None:
    """Stop if WAPDA has changed the workbook layout, rather than loading values into the wrong columns."""
    header = " ".join(str(v) for v in sheet.iloc[0:4].to_numpy().ravel() if pd.notna(v)).upper()
    for expected in ["INDUS AT TARBELA", "KABUL INFLOW AT NOWSHERA", "JEHLUM AT MANGLA",
                     "CHENAB INFLOW AT MARALA", "SYSTEM INFLOWS", "1000 X CUSECS", "LEVELS (FEET)"]:
        if expected not in header:
            sys.exit(f"Workbook layout changed: '{expected}' not found in the header. Check the file before loading.")


def read_rows(metadata: dict) -> tuple[list[dict], dict]:
    sheet = pd.read_excel(RAW_FILE, sheet_name=SHEET, header=None, engine="calamine")
    check_layout(sheet)

    data = sheet.iloc[FIRST_DATA_ROW:].copy()
    data["obs_date"] = pd.to_datetime(data[0], errors="coerce")
    data = data[data["obs_date"].notna()]
    if data["obs_date"].duplicated().any():
        sys.exit("The workbook has duplicate dates - check it before loading.")

    rows, skipped_text = [], 0
    counts = {}
    for column, (site_id, variable, unit_original, factor, unit) in COLUMNS.items():
        values = pd.to_numeric(data[column], errors="coerce")
        skipped_text += int((values.isna() & data[column].notna()).sum())  # text where a number was expected
        for day, value in zip(data["obs_date"], values):
            if pd.isna(value):
                continue  # blank in the workbook = not reported
            rows.append({
                "site_id": site_id, "variable": variable, "obs_date": day.date(),
                "value": float(value) * factor, "unit": unit,
                "value_original": float(value), "unit_original": unit_original,
                "source": metadata["source"], "raw_file": metadata["raw_file"],
                "raw_file_sha256": metadata["raw_file_sha256"],
            })
            counts[(site_id, variable)] = counts.get((site_id, variable), 0) + 1
    return rows, {"non_numeric_cells_skipped": skipped_text, "values_per_series": counts}


def main() -> None:
    if not META_FILE.exists():
        sys.exit("WAPDA file not downloaded. Run: python data-engineering/ingestion/fetch_open_files.py wapda_river_flows")
    metadata = json.loads(META_FILE.read_text(encoding="utf-8"))
    if hashlib.sha256(RAW_FILE.read_bytes()).hexdigest() != metadata["raw_file_sha256"]:
        sys.exit(f"{RAW_FILE.name} does not match its checksum - it changed after download.")

    rows, report = read_rows(metadata)
    print(f"Read {len(rows)} observed values; skipped {report['non_numeric_cells_skipped']} non-numeric cells.")

    engine = connect()
    try:
        with engine.begin() as connection:
            connection.execute(text(CREATE_TABLES_SQL))
            for site_id, site in SITES.items():
                note = ("No single location - sum of rim-station inflows" if site["latitude"] is None
                        else "Approximate location from public maps")
                connection.execute(UPSERT_SITE_SQL, {"site_id": site_id, **site, "location_note": note})
            connection.execute(UPSERT_VALUE_SQL, rows)

        with engine.connect() as connection:
            summary = connection.execute(text("""
                SELECT site_id, variable, COUNT(*) AS days, MIN(obs_date) AS first_day, MAX(obs_date) AS last_day,
                       ROUND(MIN(value)::numeric, 1) AS min_v, ROUND(AVG(value)::numeric, 1) AS mean_v,
                       ROUND(MAX(value)::numeric, 1) AS max_v, MIN(unit) AS unit
                FROM observed_daily GROUP BY site_id, variable ORDER BY site_id, variable
            """)).all()
    except OperationalError as error:
        sys.exit(f"Database error: {error.orig}")
    finally:
        engine.dispose()

    print("\nIn database now (observed_daily, WAPDA):")
    for r in summary:
        print(f"  {r.site_id:9} {r.variable:16} {r.days:5} days  {r.first_day} to {r.last_day}  "
              f"min {r.min_v}  mean {r.mean_v}  max {r.max_v} {r.unit}")


if __name__ == "__main__":
    main()
