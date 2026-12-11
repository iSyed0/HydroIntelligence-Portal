"""
HydroAI - run the data pipeline end to end
==========================================

Runs each step in order and stops at the first failure, so a broken step never feeds
bad data into the next one. Every run is logged to outputs/pipeline_runs/<time>.json
(shown on the dashboard's Data Management page).

Routine run (default) - refresh recent data and rebuild the data layers:
  1. download recent GloFAS operational discharge  (1 Jun 2025 to yesterday)
  2. download this year's ERA5 weather              (Open-Meteo)
  3. download this year's NASA POWER weather
  3b. download today's forecast inputs: ECMWF weather forecast + GloFAS discharge forecast
  4. load all three into the raw (Bronze) tables
  5. build the cleaned (Silver) layer
  6. build the features (Gold) layer - the latest row is what forecasts start from
  7. data-quality monitoring (freshness, completeness, ranges, unusual flow) -> ml.data_quality_checks

Retraining (only with --retrain), kept separate from the routine run on purpose:
  8. train and evaluate the forecasting models (new model version, tracked in MLflow)
  9. run anomaly detection (Isolation Forest)

Always last:
 10. log today's forecasts with the production model and score earlier forecasts against
     the actual values that have arrived -> ml.forecast_log, ml.performance_checks
 11. live forecast for TOMORROW (Kalabagh, Sukkur): step-by-step from the last real flow, with
     ERA5 + ECMWF forecast weather -> ml.live_forecasts (only when downloading)

With --retrain the step-by-step method is also backtested on the test years
(outputs/metrics/live_backtest.json).

Not refreshed automatically: the WAPDA workbook, HydroSHEDS, flood maps and GDACS events
change rarely - run fetch_open_files.py and their loaders by hand when needed.

Usage (from the HydroAI folder, virtual environment active)
-----------------------------------------------------------
python scripts/run_pipeline.py                 # routine refresh
python scripts/run_pipeline.py --no-download   # rebuild layers from data already downloaded
python scripts/run_pipeline.py --retrain       # routine refresh + retrain models + anomalies
"""

import argparse
import json
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = PROJECT_ROOT / "outputs" / "pipeline_runs"
INGEST = "data-engineering/ingestion"


def steps(download: bool, retrain: bool) -> list[tuple[str, list[str]]]:
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    year_start = date.today().replace(month=1, day=1).isoformat()
    plan = []
    if download:
        plan += [
            ("Download GloFAS operational discharge", [f"{INGEST}/fetch_glofas_discharge.py", "--product", "operational"]),
            ("Download ERA5 weather (this year)",
             [f"{INGEST}/fetch_openmeteo_weather.py", "--start", year_start, "--end", yesterday]),
            ("Download NASA POWER weather (this year)",
             [f"{INGEST}/fetch_nasa_power.py", "--start", year_start, "--end", yesterday]),
            ("Download forecast inputs (ECMWF weather, GloFAS forecast)", [f"{INGEST}/fetch_forecasts.py"]),
        ]
    plan += [
        ("Load GloFAS discharge", [f"{INGEST}/load_discharge_to_db.py"]),
        ("Load ERA5 weather", [f"{INGEST}/load_weather_to_db.py"]),
        ("Load NASA POWER weather", [f"{INGEST}/load_nasa_power_to_db.py"]),
        ("Build Silver layer (cleaning)", ["data-engineering/transformation/build_silver.py"]),
        ("Build Gold layer (features)", ["data-engineering/feature_engineering/build_gold.py"]),
        ("Monitor data quality", ["data-engineering/validation/monitor_data_quality.py"]),
    ]
    if retrain:
        plan += [
            ("Train forecasting models", ["ai-ml/forecasting/train_next_day.py"]),
            ("Detect anomalies (Isolation Forest)", ["ai-ml/anomaly_detection/detect_anomalies.py"]),
            ("Backtest live forecast method", ["ai-ml/forecasting/backtest_live.py"]),
        ]
    # Last: forecast from the newest data with the production model, and score earlier forecasts.
    plan.append(("Log forecasts + monitor model performance", ["ai-ml/monitoring/monitor_models.py"]))
    if download:   # needs today's forecast weather
        plan.append(("Live forecast for tomorrow", ["ai-ml/forecasting/live_forecast.py"]))
    return plan


def prune_superseded_downloads() -> int:
    """Daily downloads repeat the same start date with a later end date (e.g. besham_2026-01-01_2026-12-08
    then besham_2026-01-01_2026-12-09). Keep only the newest per (name, start); move older ones, with their
    .meta.json, to <folder>/superseded/ - kept for traceability, but no longer loaded."""
    moved = 0
    for folder in ("glofas", "open_meteo_weather", "nasa_power"):
        directory = PROJECT_ROOT / "data" / "raw" / folder
        groups: dict[str, list[Path]] = {}
        for meta in directory.glob("*.meta.json"):
            stem = meta.name.removesuffix(".meta.json").removesuffix(".json")
            parts = stem.rsplit("_", 1)            # "<name>_<start>", "<end>"
            if len(parts) == 2:
                groups.setdefault(parts[0], []).append(meta)
        for metas in groups.values():
            for old in sorted(metas)[:-1]:         # ISO end dates sort correctly; keep the last
                (directory / "superseded").mkdir(exist_ok=True)
                raw = old.with_name(old.name.removesuffix(".meta.json") + ".json")
                for path in (old, raw):
                    if path.exists():
                        path.replace(directory / "superseded" / path.name)
                moved += 1
    return moved


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the HydroAI pipeline end to end.")
    parser.add_argument("--no-download", action="store_true", help="Skip downloads; rebuild from existing raw files.")
    parser.add_argument("--retrain", action="store_true", help="Also retrain models and rerun anomaly detection.")
    args = parser.parse_args()

    started = datetime.now(timezone.utc)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = {"started_at": started.isoformat(timespec="seconds"), "download": not args.no_download,
           "retrain": args.retrain, "steps": [], "status": "running"}
    log_path = LOG_DIR / f"run_{started.strftime('%Y%m%dT%H%M%S')}.json"

    for name, command in steps(not args.no_download, args.retrain):
        if name.startswith("Load GloFAS"):          # first step after the downloads
            moved = prune_superseded_downloads()
            if moved:
                print(f"\n(moved {moved} older overlapping download(s) to superseded/)")
        print(f"\n=== {name} ===", flush=True)
        t0 = time.time()
        # Same Python as this script (the virtual environment); output shown live AND kept for the log.
        process = subprocess.run([sys.executable, *command], cwd=PROJECT_ROOT, text=True,
                                 capture_output=True, encoding="utf-8", errors="replace")
        print(process.stdout, end="")
        if process.stderr.strip():
            print(process.stderr, end="", file=sys.stderr)
        step = {"step": name, "command": " ".join(command), "seconds": round(time.time() - t0, 1),
                "status": "ok" if process.returncode == 0 else "failed",
                "output_tail": (process.stdout + process.stderr).strip().splitlines()[-8:]}
        log["steps"].append(step)
        if process.returncode != 0:
            log["status"] = "failed"
            log["failed_step"] = name
            break
    else:
        log["status"] = "ok"

    log["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    log_path.write_text(json.dumps(log, indent=2), encoding="utf-8")
    print(f"\nPipeline {log['status'].upper()} - {len(log['steps'])} step(s), log: {log_path.relative_to(PROJECT_ROOT)}")
    if log["status"] != "ok":
        print(f"Stopped at: {log['failed_step']}. Later steps were NOT run, so no layer was built from bad input.")
        sys.exit(1)


if __name__ == "__main__":
    main()
