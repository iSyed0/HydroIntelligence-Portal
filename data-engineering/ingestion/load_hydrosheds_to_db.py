"""
HydroAI - Load HydroSHEDS basins, catchments and rivers into PostGIS
====================================================================

Uses the HydroSHEDS files downloaded by fetch_open_files.py:
  data/raw/hydrosheds/hybas_as_lev08_v1c.zip      (HydroBASINS level 8 polygons)
  data/raw/hydrosheds/HydroRIVERS_v10_as_shp.zip  (HydroRIVERS river lines)

What it builds
--------------
indus_subbasins  HydroBASINS level-8 polygons that belong to the Indus River system.
catchments       One polygon per river/gauge site = every sub-basin that drains to it,
                 found by following HydroBASINS' NEXT_DOWN links upstream. Also one row
                 for the whole Indus Basin.
rivers           HydroRIVERS lines of the Indus system with upstream area >= 1,000 km2.

How the Indus is identified (no hand-drawn boundaries)
------------------------------------------------------
- The level-8 sub-basin containing the Sukkur site is found; every sub-basin with the
  same MAIN_BAS (the ID shared by all sub-basins draining to one river mouth) is the Indus.
- The river segment with the largest upstream area inside that basin is the Indus main stem
  near its mouth; every segment with the same MAIN_RIV belongs to the Indus river system.

Limitation: a level-8 sub-basin is typically a few hundred km2, so a site's catchment includes the
whole sub-basin the site sits in, even the part just downstream of it. Fine for averaging
rainfall over a large catchment; not exact at small scale.

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/load_hydrosheds_to_db.py
"""

import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import geopandas as gpd
import pandas as pd
from dotenv import load_dotenv
from shapely.geometry import Point
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "hydrosheds"
BASINS_ZIP = RAW_DIR / "hybas_as_lev08_v1c.zip"
RIVERS_ZIP = RAW_DIR / "HydroRIVERS_v10_as_shp.zip"

# Rough box around the Indus system, only used to avoid reading all of Asia's rivers.
INDUS_BBOX = (60.0, 23.0, 82.5, 37.5)  # (min lon, min lat, max lon, max lat)
MIN_RIVER_UPLAND_KM2 = 1000
EQUAL_AREA_CRS = "ESRI:102025"         # Asia North Albers Equal Area, for areas in km2


def connect():
    load_dotenv(PROJECT_ROOT / ".env")
    return create_engine(URL.create(
        "postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "postgres"), password=os.getenv("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "localhost"), port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=os.getenv("POSTGRES_DB", "hydro"),
    ))


def verify_checksum(raw_path: Path) -> dict:
    meta_path = raw_path.with_name(raw_path.name + ".meta.json")
    if not meta_path.exists():
        sys.exit(f"{raw_path.name} not downloaded. Run fetch_open_files.py first.")
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    digest = hashlib.sha256()
    with raw_path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != metadata["raw_file_sha256"]:
        sys.exit(f"{raw_path.name} does not match its checksum - it changed after download.")
    return metadata


def read_sites(engine) -> gpd.GeoDataFrame:
    """All sites with a location: GloFAS river sites and WAPDA gauge sites."""
    query = """
        SELECT station_id AS site_id, 'stations' AS site_table, geom FROM stations WHERE geom IS NOT NULL
        UNION ALL
        SELECT site_id, 'gauge_sites', geom FROM gauge_sites WHERE geom IS NOT NULL
    """
    return gpd.read_postgis(query, engine, geom_col="geom")


def upstream_ids(start_id: int, upstream_of: dict) -> set:
    """All sub-basin IDs draining into start_id (including itself), following NEXT_DOWN links."""
    found, stack = {start_id}, [start_id]
    while stack:
        for parent in upstream_of.get(stack.pop(), []):
            if parent not in found:
                found.add(parent)
                stack.append(parent)
    return found


def area_km2(geometry_series: gpd.GeoSeries) -> pd.Series:
    return geometry_series.to_crs(EQUAL_AREA_CRS).area / 1e6


def main() -> None:
    basins_meta = verify_checksum(BASINS_ZIP)
    rivers_meta = verify_checksum(RIVERS_ZIP)
    engine = connect()

    # ---- 1. Indus sub-basins -------------------------------------------------------
    print("Reading HydroBASINS level 8 ...", flush=True)
    # Note: no bbox= here - the .sbn spatial index inside the HydroSHEDS zips is unreadable
    # by GDAL ("Invalid node descriptor size"), so we read everything and filter with .cx.
    basins = gpd.read_file(f"zip://{BASINS_ZIP}").to_crs(4326)
    basins = basins.cx[INDUS_BBOX[0]:INDUS_BBOX[2], INDUS_BBOX[1]:INDUS_BBOX[3]]
    sites = read_sites(engine)

    sukkur = sites[sites["site_id"] == "sukkur"]
    if sukkur.empty:
        sys.exit("Sukkur station not found in the database - run load_discharge_to_db.py first.")
    containing = basins[basins.contains(sukkur.geometry.iloc[0])]
    if containing.empty:
        sys.exit("No HydroBASINS sub-basin contains the Sukkur site.")
    indus_main_bas = int(containing["MAIN_BAS"].iloc[0])
    indus = basins[basins["MAIN_BAS"] == indus_main_bas].copy()
    indus_area = area_km2(indus.geometry).sum()
    print(f"  Indus system: {len(indus)} sub-basins, {indus_area:,.0f} km2 (MAIN_BAS {indus_main_bas})")

    # ---- 2. Catchment of every site ------------------------------------------------
    upstream_of = defaultdict(list)                 # downstream id -> list of ids flowing into it
    for basin_id, next_down in zip(indus["HYBAS_ID"], indus["NEXT_DOWN"]):
        upstream_of[int(next_down)].append(int(basin_id))

    catchment_rows = [{
        "catchment_id": "indus_basin", "site_id": None, "site_table": None,
        "description": "Whole Indus River system (all HydroBASINS level-8 sub-basins with the Indus MAIN_BAS)",
        "subbasin_count": len(indus), "geometry": indus.geometry.union_all(),
    }]
    for _, site in sites.iterrows():
        hit = indus[indus.contains(site.geom)]
        if hit.empty:
            print(f"  {site.site_id}: not inside the Indus system - skipped")
            continue
        ids = upstream_ids(int(hit["HYBAS_ID"].iloc[0]), upstream_of)
        members = indus[indus["HYBAS_ID"].isin(ids)]
        catchment_rows.append({
            "catchment_id": f"{site.site_id}_catchment", "site_id": site.site_id, "site_table": site.site_table,
            "description": f"All level-8 sub-basins draining to {site.site_id}",
            "subbasin_count": len(members), "geometry": members.geometry.union_all(),
        })
    catchments = gpd.GeoDataFrame(catchment_rows, geometry="geometry", crs=4326)
    catchments["area_km2"] = area_km2(catchments.geometry).round(0)
    for _, row in catchments.iterrows():
        print(f"  {row.catchment_id:22} {row.area_km2:>12,.0f} km2  ({row.subbasin_count} sub-basins)")

    # ---- 3. Rivers of the Indus system ---------------------------------------------
    print("Reading HydroRIVERS (Indus area, upstream area >= 1,000 km2) ...", flush=True)
    # The zip also holds a PDF, so point GDAL at the shapefile inside its subfolder.
    rivers_path = f"zip://{RIVERS_ZIP}!HydroRIVERS_v10_as_shp/HydroRIVERS_v10_as.shp"
    rivers = gpd.read_file(rivers_path, where=f"UPLAND_SKM >= {MIN_RIVER_UPLAND_KM2}").to_crs(4326)
    rivers = rivers.cx[INDUS_BBOX[0]:INDUS_BBOX[2], INDUS_BBOX[1]:INDUS_BBOX[3]]
    indus_outline = catchments.loc[catchments["catchment_id"] == "indus_basin", "geometry"].iloc[0]
    inside = rivers[rivers.intersects(indus_outline)]
    main_stem_riv = int(inside.loc[inside["UPLAND_SKM"].idxmax(), "MAIN_RIV"])
    indus_rivers = rivers[rivers["MAIN_RIV"] == main_stem_riv].copy()
    print(f"  {len(indus_rivers)} river segments, {indus_rivers['LENGTH_KM'].sum():,.0f} km "
          f"(largest upstream area {indus_rivers['UPLAND_SKM'].max():,.0f} km2)")

    # ---- 4. Write to PostGIS -------------------------------------------------------
    indus_out = indus[["HYBAS_ID", "NEXT_DOWN", "MAIN_BAS", "SUB_AREA", "UP_AREA", "PFAF_ID", "geometry"]].copy()
    indus_out.columns = [c.lower() for c in indus_out.columns]
    indus_out["source"] = basins_meta["source"]
    indus_out["raw_file_sha256"] = basins_meta["raw_file_sha256"]

    catchments["source"] = basins_meta["source"]
    catchments["raw_file_sha256"] = basins_meta["raw_file_sha256"]

    river_cols = ["HYRIV_ID", "NEXT_DOWN", "MAIN_RIV", "LENGTH_KM", "UPLAND_SKM", "DIS_AV_CMS", "ORD_STRA", "geometry"]
    rivers_out = indus_rivers[river_cols].copy()
    rivers_out.columns = [c.lower() for c in rivers_out.columns]
    rivers_out["source"] = rivers_meta["source"]
    rivers_out["raw_file_sha256"] = rivers_meta["raw_file_sha256"]

    # Tables are rebuilt each run ("replace"): they are derived entirely from the raw files.
    for frame, table in [(indus_out, "indus_subbasins"), (catchments, "catchments"), (rivers_out, "rivers")]:
        frame = frame.rename_geometry("geom")
        frame.to_postgis(table, engine, if_exists="replace", index=False)
        with engine.begin() as connection:
            connection.execute(text(f"CREATE INDEX IF NOT EXISTS {table}_geom_idx ON {table} USING GIST (geom)"))
        print(f"  Wrote {len(frame)} rows to {table}")

    engine.dispose()
    print("Done.")


if __name__ == "__main__":
    main()
