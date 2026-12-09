"""
Data-management information for the dashboard:

list_models          trained models and their scores (ml.model_runs)
quality_summary      key results of the latest Silver quality report (Stage 2)
pipeline_history     when each pipeline step last ran, newest first

There is no scheduler yet (that comes in Stage 9 with Airflow), so the history is
rebuilt from timestamps the pipeline already records: load times of the raw tables,
quality-report files, Gold build times and model training times.
"""

import json
from datetime import datetime, timezone

from sqlalchemy import Connection, text

from app.config import PROJECT_ROOT
from app.services import NotFoundError

REPORT_DIR = PROJECT_ROOT / "outputs" / "quality_reports"


def list_models(connection: Connection, site_id: str | None, latest_only: bool) -> list[dict]:
    rows = connection.execute(text("""
        SELECT model_id, model_version, site_id, algorithm, selected, target_data_type, train_start, train_end,
               test_start, test_end, metrics_validation, metrics_test, settings,
               jsonb_array_length(features) AS n_features, created_at
        FROM ml.model_runs
        WHERE (CAST(:site AS text) IS NULL OR site_id = :site)
          AND (NOT :latest OR model_version = (SELECT MAX(model_version) FROM ml.model_runs m2
                                               WHERE m2.site_id = model_runs.site_id))
        ORDER BY site_id, model_version DESC, selected DESC, algorithm"""),
        {"site": site_id, "latest": latest_only}).mappings().all()
    if site_id and not rows:
        raise NotFoundError(f"No trained models for site '{site_id}'.")
    return [dict(r) for r in rows]


def quality_summary() -> dict:
    reports = sorted(REPORT_DIR.glob("silver_quality_*.json"), key=lambda p: p.stat().st_mtime)
    if not reports:
        raise NotFoundError("No Silver quality report yet - run data-engineering/transformation/build_silver.py.")
    report = json.loads(reports[-1].read_text(encoding="utf-8"))

    def totals(section: dict) -> dict:
        result = {"locations": len(section["locations"]), "missing_days": 0, "invalid_set_missing": 0,
                  "filled": 0, "still_missing": 0}
        for location in section["locations"].values():
            result["missing_days"] += location["missing_days_in_calendar"]
            for column in location["columns"].values():
                if column["missing_before_fill"] == location["days"]:
                    continue   # variable not measured at this site
                result["invalid_set_missing"] += column["invalid_set_missing"]
                result["filled"] += column["filled"]
                result["still_missing"] += column["still_missing"]
        return result

    wapda = report.get("observed_wapda", {})
    return {
        "report_file": reports[-1].name,
        "created": report["created"],
        "tables": {name: totals(report[key]) for name, key in
                   (("glofas_discharge", "discharge"), ("era5_weather", "weather_era5"),
                    ("nasa_weather", "weather_nasa"), ("wapda_observed", "observed_wapda")) if key in report},
        "discharge_flags": {site: {k: v for k, v in flags.items() if k not in ("jump_dates",)}
                            for site, flags in report["discharge"]["flags"].items()},
        "wapda_entry_errors": wapda.get("entry_errors", {}).get("values_set_missing", []),
        "wapda_jump_days": {site: f["inflow_jump_days"] for site, f in wapda.get("flags", {}).items()},
        "nasa_lowland_snow_days": report["weather_nasa"].get("lowland_snow_days_flagged", {}),
        "precipitation_era5_vs_nasa": report.get("precipitation_era5_vs_nasa", {}),
        "temperature_order_violations": report.get("temperature_order_violations", {}),
        "settings": report.get("settings", {}),
    }


def pipeline_history(connection: Connection) -> list[dict]:
    events = []
    for table, step in (("public.discharge_daily", "Ingest GloFAS discharge (reanalysis + operational)"),
                        ("public.weather_daily", "Ingest ERA5 weather"),
                        ("public.nasa_power_daily", "Ingest NASA POWER weather"),
                        ("public.observed_daily", "Ingest WAPDA observations")):
        when, rows = connection.execute(text(f"SELECT MAX(loaded_at), COUNT(*) FROM {table}")).one()
        if when:
            events.append({"time": when, "step": step, "detail": f"{rows:,} rows in {table}"})
    for path in REPORT_DIR.glob("*.json"):
        kind = "Build Silver layer (cleaning) + quality report" if path.name.startswith("silver") \
            else "Discharge quality check"
        events.append({"time": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc),
                       "step": kind, "detail": path.name})
    if connection.execute(text("SELECT to_regclass('gold.feature_catalogue')")).scalar():
        for built_at, catalogue in connection.execute(text("SELECT built_at, catalogue FROM gold.feature_catalogue")):
            sites = ", ".join(f"{s} {i['rows']:,} rows" for s, i in catalogue.get("sites", {}).items())
            events.append({"time": built_at, "step": "Build Gold layer (features)", "detail": sites})
    for version, trained_at, models in connection.execute(text(
            "SELECT model_version, MAX(created_at), COUNT(*) FROM ml.model_runs GROUP BY model_version")):
        events.append({"time": trained_at, "step": "Train models", "detail": f"version {version}, {models} models"})
    if connection.execute(text("SELECT to_regclass('ml.anomalies')")).scalar():
        for version, ran_at, found in connection.execute(text(
                "SELECT model_version, MAX(created_at), COUNT(*) FROM ml.anomalies GROUP BY model_version")):
            events.append({"time": ran_at, "step": "Detect anomalies (Isolation Forest)",
                           "detail": f"version {version}, {found} anomalous days"})
    # Full pipeline runs (scripts/run_pipeline.py), one entry per run with its result.
    for path in (PROJECT_ROOT / "outputs" / "pipeline_runs").glob("run_*.json"):
        run = json.loads(path.read_text(encoding="utf-8"))
        steps = run.get("steps", [])
        detail = (f"{run['status'].upper()} - {len(steps)} steps, "
                  f"{sum(s['seconds'] for s in steps):.0f} s"
                  + (f", stopped at '{run['failed_step']}'" if run.get("failed_step") else "")
                  + (", with retraining" if run.get("retrain") else ""))
        events.append({"time": datetime.fromisoformat(run["started_at"]), "step": "Pipeline run (run_pipeline.py)",
                       "detail": detail})
    return sorted(events, key=lambda e: e["time"], reverse=True)
