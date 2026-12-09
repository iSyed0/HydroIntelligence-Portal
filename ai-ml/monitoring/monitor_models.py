"""
HydroAI - forecast log and model-performance monitoring (Stage 9)
=================================================================

1. Forecast log (ml.forecast_log)
   For each site, the production model (selected, newest version) predicts the next day
   for every Gold row after its training period that has no forecast yet. Each forecast
   records the model, its input data type and whether it was made
     'live'      - from the newest day available at run time, or
     'backfill'  - for a past day, made afterwards (same inputs as a live run would have had,
                   but computed later; shown separately for honesty).
   Running daily therefore logs one new live forecast per site and day.

2. Performance monitoring (ml.performance_checks)
   Once the actual value for a forecast day exists (GloFAS operational/reanalysis or WAPDA
   measured), forecasts are scored over the last 30 and 90 scored days: MAE, RMSE, and RMSE
   skill against persistence ("tomorrow = today"). Status:
     ok       skill >= 0  (the model beats persistence)
     warning  skill <  0  over at least MIN_SCORED forecasts - the model is no longer adding
                         value; consider retraining (scripts/run_pipeline.py --retrain)
     no_data  too few scored forecasts yet

Usage (from the HydroAI folder):  python ai-ml/monitoring/monitor_models.py
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WINDOWS = (30, 90)
MIN_SCORED = 20

TABLES_SQL = """
CREATE SCHEMA IF NOT EXISTS ml;
CREATE TABLE IF NOT EXISTS ml.forecast_log (
    site_id          TEXT NOT NULL,
    based_on_date    DATE NOT NULL,
    issued_for_date  DATE NOT NULL,
    model_id         TEXT NOT NULL,
    model_version    TEXT NOT NULL,
    predicted_m3s    DOUBLE PRECISION NOT NULL,
    persistence_m3s  DOUBLE PRECISION NOT NULL,
    input_data_type  TEXT NOT NULL,
    mode             TEXT NOT NULL CHECK (mode IN ('live', 'backfill')),
    issued_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id, based_on_date, model_id)
);
CREATE TABLE IF NOT EXISTS ml.performance_checks (
    checked_at         TIMESTAMPTZ NOT NULL,
    site_id            TEXT NOT NULL,
    model_id           TEXT NOT NULL,
    window_days        INTEGER NOT NULL,
    scored             INTEGER NOT NULL,
    first_day          DATE,
    last_day           DATE,
    actual_data_types  TEXT,
    mae                DOUBLE PRECISION,
    rmse               DOUBLE PRECISION,
    persistence_rmse   DOUBLE PRECISION,
    skill_vs_persistence DOUBLE PRECISION,
    status             TEXT NOT NULL,
    message            TEXT NOT NULL,
    PRIMARY KEY (checked_at, site_id, window_days)
);
"""

ACTUALS_SQL = {
    "glofas": "SELECT obs_date, discharge_m3s AS actual, data_type FROM silver.discharge_daily WHERE location_id = :s",
    "wapda": "SELECT obs_date, inflow_m3s AS actual, data_type FROM silver.observed_daily_wapda WHERE location_id = :s",
}


def connect():
    load_dotenv(PROJECT_ROOT / ".env")
    return create_engine(URL.create(
        "postgresql+psycopg", username=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", ""), host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")), database=os.getenv("POSTGRES_DB", "hydro")))


def production_models(connection) -> list[dict]:
    return [dict(r) for r in connection.execute(text("""
        SELECT DISTINCT ON (site_id) site_id, model_id, model_version, model_file, features, train_end, target_data_type
        FROM ml.model_runs WHERE selected ORDER BY site_id, model_version DESC""")).mappings()]


def log_forecasts(connection, model: dict) -> tuple[int, int]:
    site = model["site_id"]
    done = set(connection.execute(text("SELECT based_on_date FROM ml.forecast_log WHERE site_id = :s AND model_id = :m"),
                                  {"s": site, "m": model["model_id"]}).scalars())
    gold = pd.read_sql(text(f"SELECT * FROM gold.features_next_day_{site} WHERE obs_date > :t ORDER BY obs_date"),
                       connection, params={"t": model["train_end"]})
    gold = gold[~gold["obs_date"].isin(done)]
    if gold.empty:
        return 0, 0
    features = model["features"] if isinstance(model["features"], list) else json.loads(model["features"])
    estimator = joblib.load(PROJECT_ROOT / model["model_file"])
    predicted = np.clip(gold["q_t"].to_numpy() + estimator.predict(gold[features]), 0, None)
    newest = connection.execute(text(f"SELECT MAX(obs_date) FROM gold.features_next_day_{site}")).scalar()
    rows = [{"site_id": site, "based_on_date": d, "issued_for_date": d + pd.Timedelta(days=1),
             "model_id": model["model_id"], "model_version": model["model_version"], "predicted_m3s": float(p),
             "persistence_m3s": float(q), "input_data_type": t, "mode": "live" if d == newest else "backfill"}
            for d, p, q, t in zip(gold["obs_date"], predicted, gold["q_t"], gold["input_data_type"])]
    connection.execute(text("""
        INSERT INTO ml.forecast_log (site_id, based_on_date, issued_for_date, model_id, model_version,
                                     predicted_m3s, persistence_m3s, input_data_type, mode)
        VALUES (:site_id, :based_on_date, :issued_for_date, :model_id, :model_version,
                :predicted_m3s, :persistence_m3s, :input_data_type, :mode)
        ON CONFLICT DO NOTHING"""), rows)
    return len(rows), sum(r["mode"] == "live" for r in rows)


def check_performance(connection, model: dict, checked_at: datetime) -> list[dict]:
    site = model["site_id"]
    kind = "wapda" if model["target_data_type"] == "observed_gauge" else "glofas"
    forecasts = pd.read_sql(text("SELECT issued_for_date, predicted_m3s, persistence_m3s FROM ml.forecast_log "
                                 "WHERE site_id = :s AND model_id = :m"), connection,
                            params={"s": site, "m": model["model_id"]})
    actuals = pd.read_sql(text(ACTUALS_SQL[kind]), connection, params={"s": site})
    scored = forecasts.merge(actuals, left_on="issued_for_date", right_on="obs_date").dropna(subset=["actual"])
    scored = scored.sort_values("issued_for_date")
    checks = []
    for window in WINDOWS:
        part = scored.tail(window)
        row = {"checked_at": checked_at, "site_id": site, "model_id": model["model_id"], "window_days": window,
               "scored": len(part), "first_day": None, "last_day": None, "actual_data_types": None,
               "mae": None, "rmse": None, "persistence_rmse": None, "skill_vs_persistence": None}
        if len(part) < MIN_SCORED:
            row.update(status="no_data", message=f"Only {len(part)} forecasts have a known actual value yet.")
        else:
            error = part["predicted_m3s"] - part["actual"]
            rmse = float(np.sqrt((error ** 2).mean()))
            p_rmse = float(np.sqrt(((part["persistence_m3s"] - part["actual"]) ** 2).mean()))
            skill = 1 - rmse / p_rmse if p_rmse > 0 else None
            row.update(first_day=part["issued_for_date"].min(), last_day=part["issued_for_date"].max(),
                       actual_data_types=",".join(sorted(part["data_type"].unique())),
                       mae=float(error.abs().mean()), rmse=rmse, persistence_rmse=p_rmse, skill_vs_persistence=skill)
            if skill is not None and skill < 0:
                row.update(status="warning", message=f"Model is WORSE than persistence over the last {len(part)} "
                                                     f"scored days (skill {skill:+.1%}). Consider retraining.")
            else:
                row.update(status="ok", message=f"Model beats persistence over the last {len(part)} scored days "
                                                f"(skill {skill:+.1%}).")
        checks.append(row)
    return checks


def main() -> None:
    engine = connect()
    checked_at = datetime.now(timezone.utc)
    all_checks = []
    with engine.begin() as connection:
        connection.execute(text(TABLES_SQL))
        for model in production_models(connection):
            logged, live = log_forecasts(connection, model)
            checks = check_performance(connection, model, checked_at)
            all_checks += checks
            print(f"[{model['site_id']:9}] {model['model_id']}: logged {logged} new forecast(s) ({live} live)")
            for c in checks:
                print(f"   last {c['window_days']:3} scored: {c['status']:8} {c['message']}"
                      + (f"  [actuals: {c['actual_data_types']}]" if c["actual_data_types"] else ""))
        if all_checks:
            connection.execute(text("""
                INSERT INTO ml.performance_checks (checked_at, site_id, model_id, window_days, scored, first_day, last_day,
                    actual_data_types, mae, rmse, persistence_rmse, skill_vs_persistence, status, message)
                VALUES (:checked_at, :site_id, :model_id, :window_days, :scored, :first_day, :last_day,
                    :actual_data_types, :mae, :rmse, :persistence_rmse, :skill_vs_persistence, :status, :message)"""),
                all_checks)
    engine.dispose()
    if any(c["status"] == "warning" for c in all_checks):
        print("\nWARNING: at least one model is worse than persistence - see ml.performance_checks.")


if __name__ == "__main__":
    sys.exit(main())
