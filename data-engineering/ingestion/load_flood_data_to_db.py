"""
HydroAI - Load flood events and flood extents into PostGIS
==========================================================

Inputs (downloaded by fetch_open_files.py):
  data/raw/flood_events/gdacs_flood_events_pakistan.json
      GDACS recorded flood events for Pakistan (UN OCHA / European Commission JRC).
  data/raw/flood_extents/viirs_20220701_20220831_floodextent_pak.zip
      NOAA VIIRS satellite flood extent, 1 Jul - 31 Aug 2022 (via HDX / UNOSAT page).

Tables (rebuilt from the raw files on every run)
------------------------------------------------
flood_events    one row per GDACS event: dates, alert level, severity text, GLIDE number,
                link to the GDACS report, and the event's representative point.
flood_extents   satellite-derived flood-water polygons, with their period, sensor,
                validation status and area.

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/load_flood_data_to_db.py
"""

import hashlib
import json
import os
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from dotenv import load_dotenv
from shapely.geometry import shape
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EVENTS_FILE = PROJECT_ROOT / "data" / "raw" / "flood_events" / "gdacs_flood_events_pakistan.json"
EXTENT_FILE = PROJECT_ROOT / "data" / "raw" / "flood_extents" / "viirs_20220701_20220831_floodextent_pak.zip"
EQUAL_AREA_CRS = "ESRI:102025"


def connect():
    load_dotenv(PROJECT_ROOT / ".env")
    return create_engine(URL.create(
        "postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "postgres"), password=os.getenv("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "localhost"), port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "hydro"),
    ))


def verified_metadata(raw_path: Path) -> dict:
    meta_path = raw_path.with_name(raw_path.name + ".meta.json")
    if not meta_path.exists():
        sys.exit(f"{raw_path.name} not downloaded. Run fetch_open_files.py first.")
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    if hashlib.sha256(raw_path.read_bytes()).hexdigest() != metadata["raw_file_sha256"]:
        sys.exit(f"{raw_path.name} does not match its checksum - it changed after download.")
    return metadata


def build_events(metadata: dict) -> gpd.GeoDataFrame:
    features = json.loads(EVENTS_FILE.read_text(encoding="utf-8"))["features"]
    rows = []
    for feature in features:
        p = feature["properties"]
        rows.append({
            "event_id": f"gdacs_{p['eventid']}",
            "source_event_id": int(p["eventid"]),
            "episode_id": int(p["episodeid"]),
            "name": p.get("name"),
            "start_date": pd.to_datetime(p["fromdate"]).date(),
            "end_date": pd.to_datetime(p["todate"]).date(),
            "alert_level": str(p.get("alertlevel", "")).capitalize() or None,
            "severity_text": (p.get("severitydata") or {}).get("severitytext"),
            "glide": p.get("glide") or None,
            "description": p.get("description"),
            "report_url": (p.get("url") or {}).get("report"),
            "data_type": "recorded_event_catalogue",
            "source": metadata["source"],
            "raw_file_sha256": metadata["raw_file_sha256"],
            "geometry": shape(feature["geometry"]),
        })
    events = gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)
    if events["event_id"].duplicated().any():
        sys.exit("GDACS file has duplicate event IDs - check it before loading.")
    return events.sort_values("start_date").reset_index(drop=True)


def build_extents(metadata: dict) -> gpd.GeoDataFrame:
    raw = gpd.read_file(f"zip://{EXTENT_FILE}").to_crs(4326)
    extents = gpd.GeoDataFrame({
        "extent_id": [f"viirs_2022_{i}" for i in range(len(raw))],
        "event_code": raw["EventCode"],                     # UNOSAT code, e.g. FL20220808PAK
        "period_start": pd.Timestamp("2022-07-01").date(),  # from the file name / dataset title
        "period_end": pd.to_datetime(raw["Sensor_Dat"]).dt.date,
        "water_class": raw["Water_Clas"],
        "sensor": raw["Sensor_ID"],
        "validation_status": raw["Field_Vali"],
        "area_km2_published": (raw["Area_m2"] / 1e6).round(1),
        "data_type": "satellite_derived",
        "source": metadata["source"],
        "licence": metadata["licence"],
        "raw_file_sha256": metadata["raw_file_sha256"],
    }, geometry=raw.geometry.make_valid(), crs=4326)
    extents["area_km2_computed"] = (extents.geometry.to_crs(EQUAL_AREA_CRS).area / 1e6).round(1)
    return extents


def main() -> None:
    events = build_events(verified_metadata(EVENTS_FILE))
    extents = build_extents(verified_metadata(EXTENT_FILE))
    engine = connect()

    for frame, table in [(events, "flood_events"), (extents, "flood_extents")]:
        frame = frame.rename_geometry("geom")
        frame.to_postgis(table, engine, if_exists="replace", index=False)
        with engine.begin() as connection:
            connection.execute(text(f"CREATE INDEX IF NOT EXISTS {table}_geom_idx ON {table} USING GIST (geom)"))
        print(f"Wrote {len(frame)} rows to {table}")
    engine.dispose()

    print("\nGDACS flood events (Pakistan):")
    for e in events.itertuples():
        print(f"  {e.start_date} to {e.end_date}  {e.alert_level:7} {e.severity_text or ''}")
    for x in extents.itertuples():
        print(f"\nFlood extent {x.extent_id}: {x.period_start} to {x.period_end}, {x.sensor}, "
              f"{x.area_km2_computed:,.0f} km2 (published {x.area_km2_published:,.0f}), {x.validation_status}")


if __name__ == "__main__":
    main()
