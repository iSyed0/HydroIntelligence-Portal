"""
HydroAI - Stage 1: Download open single-file datasets
=====================================================

Downloads open datasets that are published as single files (Excel, zip, JSON)
into the Bronze (raw) layer, each with a .meta.json describing where it came from.

Datasets (all free, no account)
-------------------------------
wapda_river_flows   WAPDA "River Flows and Levels" workbook: OBSERVED daily Tarbela & Mangla
                    levels/inflows/outflows, Kabul at Nowshera, Chenab at Marala (2016 onward).
hydrorivers_asia    HydroSHEDS HydroRIVERS v1.0, Asia: river network lines.
hydrobasins_lev08   HydroSHEDS HydroBASINS v1c, Asia, level 8: catchment polygons.
viirs_flood_2022    NOAA VIIRS flood extent for Pakistan, 1 Jul - 31 Aug 2022 (via HDX).
gdacs_floods_pak    GDACS (UN / European Commission) recorded flood events for Pakistan.
admin_boundaries_ocha  OCHA COD-AB Pakistan: country, province, district, tehsil boundaries.
admin_boundaries_uc    ALHASAN Systems union council boundaries (community-compiled, not official).

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python data-engineering/ingestion/fetch_open_files.py              # all datasets
python data-engineering/ingestion/fetch_open_files.py wapda_river_flows
python data-engineering/ingestion/fetch_open_files.py --force      # re-download

Already-downloaded files are skipped unless --force is given.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW_ROOT = PROJECT_ROOT / "data" / "raw"

DATASETS = {
    "wapda_river_flows": {
        "url": "https://wapda.gov.pk/wp-content/uploads/2024/12/GRAPH-DG-16-for-MAIL-2.xls",
        "folder": "wapda",
        "file_name": "wapda_river_flows_and_levels.xls",
        "source": "WAPDA (Water and Power Development Authority), River Flows and Levels",
        "landing_page": "https://www.wapda.gov.pk/river-flow",
        "data_type": "observed_gauge",
        "licence": "Published openly by WAPDA; no licence stated - cite WAPDA as the source",
    },
    "hydrorivers_asia": {
        "url": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_as_shp.zip",
        "folder": "hydrosheds",
        "file_name": "HydroRIVERS_v10_as_shp.zip",
        "source": "HydroSHEDS HydroRIVERS v1.0 (WWF / McGill University)",
        "landing_page": "https://www.hydrosheds.org/products/hydrorivers",
        "data_type": "derived_geospatial",
        "licence": "HydroSHEDS licence: free for non-commercial and commercial use with attribution",
    },
    "hydrobasins_lev08": {
        "url": "https://data.hydrosheds.org/file/HydroBASINS/standard/hybas_as_lev08_v1c.zip",
        "folder": "hydrosheds",
        "file_name": "hybas_as_lev08_v1c.zip",
        "source": "HydroSHEDS HydroBASINS v1c, level 8 (WWF / McGill University)",
        "landing_page": "https://www.hydrosheds.org/products/hydrobasins",
        "data_type": "derived_geospatial",
        "licence": "HydroSHEDS licence: free for non-commercial and commercial use with attribution",
    },
    "viirs_flood_2022": {
        "url": ("https://data.humdata.org/dataset/f685e623-a539-4af0-92ff-19b737ec95b3/resource/"
                "fa89ec39-8dd0-4abe-b97e-0a3d9e9627a5/download/viirs_20220701_20220831_floodextent_pak.zip"),
        "folder": "flood_extents",
        "file_name": "viirs_20220701_20220831_floodextent_pak.zip",
        "source": "NOAA VIIRS flood extent, Pakistan, 1 July - 31 August 2022, via HDX (UNOSAT dataset page)",
        "landing_page": "https://data.humdata.org/dataset/satellite-detected-water-extents-between-01-and-29-august-2022-over-pakistan",
        "data_type": "satellite_derived",
        "licence": "CC BY-SA (Creative Commons Attribution Share-Alike)",
    },
    "gdacs_floods_pak": {
        "url": ("https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH"
                "?eventlist=FL&country=Pakistan&fromdate=1997-01-01&todate=2025-12-31"),
        "folder": "flood_events",
        "file_name": "gdacs_flood_events_pakistan.json",
        "source": "GDACS - Global Disaster Alert and Coordination System (UN OCHA / European Commission JRC)",
        "landing_page": "https://www.gdacs.org/",
        "data_type": "recorded_event_catalogue",
        "licence": "GDACS terms of use: free use with attribution",
    },
    "admin_boundaries_ocha": {
        "url": ("https://data.humdata.org/dataset/a64d1ff2-7158-48c7-887d-6af69ce21906/resource/"
                "429e027d-2054-44c5-a23a-951f8d39c3d9/download/pak_admin_boundaries.geojson.zip"),
        "folder": "admin_boundaries",
        "file_name": "pak_admin_boundaries.geojson.zip",
        "source": "OCHA COD-AB Pakistan - Subnational Administrative Boundaries (admin 0-3: country, province, district, tehsil), via HDX",
        "landing_page": "https://data.humdata.org/dataset/cod-ab-pak",
        "data_type": "derived_geospatial",
        "licence": "CC BY-IGO (Creative Commons Attribution for Intergovernmental Organisations)",
    },
    "admin_boundaries_uc": {
        "url": ("https://data.humdata.org/dataset/3bb81a2f-fede-47ad-892a-00c47ddf607e/resource/"
                "45a71b80-4bdc-4ae3-805d-6863dfca87d4/download/adminbdy-shapefile.rar"),
        "folder": "admin_boundaries",
        "file_name": "alhasan_adminbdy_shapefile.rar",
        "source": ("ALHASAN Systems - Pakistan Union Council boundaries (community-compiled from public sources; "
                   "NOT an official dataset), via HDX"),
        "landing_page": "https://data.humdata.org/dataset/pakistan-union-council-boundaries-along-with-other-admin-boundaries-dataset",
        "data_type": "derived_geospatial",
        "licence": "Public Domain / CC0 (publisher notes it may not be suitable for legal, engineering or surveying use)",
    },
}

CHUNK_BYTES = 1024 * 1024
MAX_ATTEMPTS = 3


def download_file(url: str, target: Path) -> None:
    """Stream a file to disk (so big files never sit in memory), retrying on failure."""
    temporary = target.with_suffix(target.suffix + ".part")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with requests.get(url, stream=True, timeout=120) as response:
                response.raise_for_status()
                expected = int(response.headers.get("Content-Length", 0))
                received = 0
                with temporary.open("wb") as handle:
                    for chunk in response.iter_content(CHUNK_BYTES):
                        handle.write(chunk)
                        received += len(chunk)
            if expected and received != expected:
                raise IOError(f"incomplete download: {received} of {expected} bytes")
            temporary.replace(target)  # only a complete file gets the real name
            return
        except (requests.RequestException, IOError) as error:
            print(f"  Attempt {attempt}/{MAX_ATTEMPTS} failed: {error}")
            if attempt < MAX_ATTEMPTS:
                time.sleep(10 * attempt)
    # Some servers (e.g. data.hydrosheds.org) drop Python's secure connection but accept
    # the curl.exe built into Windows 10/11, which uses Windows' own TLS. Try it as a fallback.
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if curl:
        print("  Retrying with curl ...", flush=True)
        temporary.unlink(missing_ok=True)
        result = subprocess.run([curl, "-sSL", "--fail", "--retry", "5", "--retry-all-errors",
                                 "-C", "-", "-o", str(temporary), url])
        if result.returncode == 0 and temporary.exists() and temporary.stat().st_size > 0:
            temporary.replace(target)
            return
    temporary.unlink(missing_ok=True)
    sys.exit(f"Could not download {url}")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(dataset_id: str, force: bool) -> None:
    info = DATASETS[dataset_id]
    folder = RAW_ROOT / info["folder"]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / info["file_name"]
    meta_path = folder / f"{info['file_name']}.meta.json"

    if meta_path.exists() and target.exists() and not force:
        print(f"[{dataset_id}] already downloaded - skipped")
        return

    print(f"[{dataset_id}] downloading {info['url']}", flush=True)
    download_file(info["url"], target)
    metadata = {
        "dataset_id": dataset_id,
        **{key: value for key, value in info.items() if key not in ("folder",)},
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "raw_file": target.name,
        "size_bytes": target.stat().st_size,
        "raw_file_sha256": sha256_of(target),
    }
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  Saved {target.relative_to(PROJECT_ROOT)} ({metadata['size_bytes'] / 1e6:.1f} MB)", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download open single-file datasets (raw / Bronze layer).")
    parser.add_argument("datasets", nargs="*", help=f"Datasets to download (default: all). Options: {', '.join(DATASETS)}")
    parser.add_argument("--force", action="store_true", help="Download again even if already present.")
    args = parser.parse_args()
    unknown = [name for name in args.datasets if name not in DATASETS]
    if unknown:
        sys.exit(f"Unknown dataset(s): {', '.join(unknown)}. Options: {', '.join(DATASETS)}")
    for dataset_id in args.datasets or list(DATASETS):
        fetch(dataset_id, args.force)
    print("Done.")


if __name__ == "__main__":
    main()
