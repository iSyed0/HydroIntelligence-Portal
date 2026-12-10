"""
HydroAI - Load Pakistan administrative boundaries into PostGIS
==============================================================

Uses the files downloaded by fetch_open_files.py:
  data/raw/admin_boundaries/pak_admin_boundaries.geojson.zip   OCHA COD-AB (official humanitarian dataset)
  data/raw/admin_boundaries/alhasan_adminbdy_shapefile.rar      ALHASAN Systems union councils (community data)

Builds one table, public.admin_boundaries, with one row per area:

  level  level_name      source  count   meaning
  0      national        OCHA      2     Pakistan, and Jammu and Kashmir (published by OCHA as a separate,
                                         disputed area - kept exactly as published, disputed = true)
  1      province        OCHA      9     provinces / territories
  2      division        OCHA     40     divisions
  3      district        OCHA    165     districts
  4      tehsil          OCHA    578     tehsils
  5      union_council   ALHASAN ~5,900  union councils - Punjab, Sindh, Khyber Pakhtunkhwa, Balochistan only.
                                         Community-compiled from public sources, NOT official (official = false).

Notes
-----
- Union-council hierarchy (province / district / tehsil) comes from the ALHASAN file itself; its names
  are not matched to OCHA's and may be spelt differently.
- label_point = a point guaranteed inside each area (ST_PointOnSurface), used for map labels.
- Boundaries and names are as published; they do not imply any official position.
- The .rar is unpacked with tar.exe (built into Windows 10/11; libarchive reads RAR) or bsdtar/unrar.

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/load_admin_boundaries_to_db.py
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from dotenv import load_dotenv
from shapely.geometry import MultiPolygon
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "admin_boundaries"
OCHA_ZIP = RAW_DIR / "pak_admin_boundaries.geojson.zip"
UC_RAR = RAW_DIR / "alhasan_adminbdy_shapefile.rar"
UC_DIR = RAW_DIR / "alhasan_extracted"
EQUAL_AREA_CRS = "ESRI:102025"   # Asia North Albers Equal Area, for areas in km2

OCHA_LEVELS = {0: "national", 1: "province", 2: "division", 3: "district", 4: "tehsil"}
COLUMNS = ["level", "level_name", "code", "name", "province", "division", "district", "tehsil",
           "disputed", "official", "source", "licence", "area_km2", "geometry"]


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
    if not raw_path.exists() or not meta_path.exists():
        sys.exit(f"{raw_path.name} not downloaded. Run: python data-engineering/ingestion/fetch_open_files.py "
                 "admin_boundaries_ocha admin_boundaries_uc")
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    digest = hashlib.sha256()
    with raw_path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != metadata["raw_file_sha256"]:
        sys.exit(f"{raw_path.name} does not match its checksum - it changed after download.")
    return metadata


def to_multipolygon(geom):
    """Keep only polygon parts (make_valid can return collections) as one MultiPolygon."""
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type == "MultiPolygon":
        return geom
    if geom.geom_type == "Polygon":
        return MultiPolygon([geom])
    parts = [p for g in getattr(geom, "geoms", []) for p in ([g] if g.geom_type == "Polygon" else getattr(g, "geoms", []))
             if p.geom_type == "Polygon"]
    return MultiPolygon(parts) if parts else None

def read_ocha(meta: dict) -> gpd.GeoDataFrame:
    parts = []
    for level, level_name in OCHA_LEVELS.items():
        g = gpd.read_file(f"zip://{OCHA_ZIP}!pak_admin{level}.geojson")
        out = gpd.GeoDataFrame({
            "level": level, "level_name": level_name,
            "code": g[f"adm{level}_pcode"], "name": g[f"adm{level}_name"],
            "province": g["adm1_name"] if level >= 1 else None,
            "division": g["adm2_name"] if level >= 2 else None,
            "district": g["adm3_name"] if level >= 3 else None,
            "tehsil": g["adm4_name"] if level >= 4 else None,
            "disputed": g["adm0_pcode"].eq("XJK"),
            "official": True, "source": meta["source"], "licence": meta["licence"],
        }, geometry=g.geometry, crs=g.crs)
        parts.append(out)
        print(f"  OCHA admin{level} ({level_name}): {len(out)} areas", flush=True)
    return pd.concat(parts, ignore_index=True)


def extract_rar() -> Path:
    shp = next(UC_DIR.rglob("Union_Council.shp"), None) if UC_DIR.exists() else None
    if shp:
        return shp
    UC_DIR.mkdir(parents=True, exist_ok=True)
    for tool in (["tar.exe", "-xf"], ["bsdtar", "-xf"], ["unrar", "x", "-o+"]):
        exe = shutil.which(tool[0])
        if not exe:
            continue
        cmd = [exe, *tool[1:], str(UC_RAR)] + (["-C", str(UC_DIR)] if "tar" in tool[0] else [str(UC_DIR)])
        if subprocess.run(cmd).returncode == 0:
            shp = next(UC_DIR.rglob("Union_Council.shp"), None)
            if shp:
                return shp
    sys.exit("Could not unpack the union council .rar - install bsdtar or unrar (Windows tar.exe works).")


def read_union_councils(meta: dict) -> gpd.GeoDataFrame:
    uc = gpd.read_file(extract_rar())
    tidy = lambda s: s.astype("string").str.strip().replace({"": pd.NA})
    province = tidy(uc["PROVINCE"]).str.title()   # one row says "SINDH"
    out = gpd.GeoDataFrame({
        "level": 5, "level_name": "union_council",
        "code": uc["UC_C"].astype("Int64").astype("string"),
        "name": tidy(uc["UC"]).fillna("Unnamed union council"),
        "province": province, "division": None,
        "district": tidy(uc["DISTRICT"]), "tehsil": tidy(uc["TEHSIL"]),
        "disputed": False, "official": False, "source": meta["source"], "licence": meta["licence"],
    }, geometry=uc.geometry, crs=uc.crs or "EPSG:4326")
    print(f"  ALHASAN union councils: {len(out)} areas ({int(tidy(uc['UC']).isna().sum())} without a name)", flush=True)
    return out


def main() -> None:
    ocha_meta = verify_checksum(OCHA_ZIP)
    uc_meta = verify_checksum(UC_RAR)
    print("Reading boundaries ...", flush=True)
    frame = pd.concat([read_ocha(ocha_meta), read_union_councils(uc_meta)], ignore_index=True)
    frame = gpd.GeoDataFrame(frame, geometry="geometry", crs="EPSG:4326")

    # Repair, force MultiPolygon, compute area.
    frame["geometry"] = frame.geometry.make_valid().apply(to_multipolygon)
    frame = frame[frame.geometry.notna()]
    frame["area_km2"] = frame.geometry.to_crs(EQUAL_AREA_CRS).area / 1e6
    frame = frame[COLUMNS].rename_geometry("geom")

    engine = connect()
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS public.admin_boundaries"))
    frame.to_postgis("admin_boundaries", engine, schema="public", if_exists="replace", index=False, chunksize=2000)
    with engine.begin() as conn:
        conn.execute(text("""
            ALTER TABLE public.admin_boundaries ADD COLUMN id serial PRIMARY KEY;
            ALTER TABLE public.admin_boundaries ADD COLUMN label_point geometry(Point, 4326);
            ALTER TABLE public.admin_boundaries ADD COLUMN loaded_at timestamptz DEFAULT now();
            UPDATE public.admin_boundaries SET label_point = ST_PointOnSurface(geom), loaded_at = now();
            CREATE INDEX admin_boundaries_geom_idx ON public.admin_boundaries USING gist (geom);
            CREATE INDEX admin_boundaries_level_idx ON public.admin_boundaries (level);
            COMMENT ON TABLE public.admin_boundaries IS
              'Pakistan administrative boundaries. Levels 0-4: OCHA COD-AB (CC BY-IGO). Level 5 union councils: '
              'ALHASAN Systems, community-compiled, not official (CC0). Jammu and Kashmir is a separate disputed '
              'area as published by OCHA (disputed = true). Boundaries do not imply any official position.';
        """))
        counts = conn.execute(text(
            "SELECT level, level_name, count(*), sum(disputed::int) FROM public.admin_boundaries GROUP BY 1, 2 ORDER BY 1")).all()
    print("\nLoaded public.admin_boundaries:")
    for level, name, n, disputed in counts:
        print(f"  level {level} {name:<14} {n:>6} areas" + (f"  ({disputed} disputed)" if disputed else ""))


if __name__ == "__main__":
    main()
