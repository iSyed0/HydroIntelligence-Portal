"""
Model predictions.

get_predictions     stored test-period predictions (ml.predictions), for charts of
                    "model vs actual" on years the model never trained on.
predict_discharge   runs a trained model now: loads the site's selected model file,
                    reads that day's inputs from the Gold table, and predicts the next day.

Traceability: every answer names the exact model_id and model_version, and that model's
row in ml.model_runs records its training dates, inputs, scores and data fingerprint.
"""

import json
import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import Connection, text

from app.config import PROJECT_ROOT
from app.services import BadRequestError, NotFoundError, ServiceUnavailableError
from app.services.observations import check_dates

SAFE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def find_model(connection: Connection, site_id: str, algorithm: str | None = None,
               model_version: str | None = None) -> dict:
    """The selected model (or the named algorithm) of the latest (or given) version for a site."""
    row = connection.execute(text("""
        SELECT * FROM ml.model_runs
        WHERE site_id = :site
          AND model_version = COALESCE(:version, (SELECT MAX(model_version) FROM ml.model_runs WHERE site_id = :site))
          AND (CASE WHEN CAST(:algorithm AS text) IS NULL THEN selected ELSE algorithm = :algorithm END)
        LIMIT 1"""), {"site": site_id, "version": model_version, "algorithm": algorithm}).mappings().first()
    if row is None:
        sites = connection.execute(text("SELECT DISTINCT site_id FROM ml.model_runs ORDER BY 1")).scalars().all()
        detail = f"algorithm '{algorithm}' " if algorithm else ""
        raise NotFoundError(f"No {detail}model for site '{site_id}'"
                            f"{f' in version {model_version}' if model_version else ''}. "
                            f"Sites with models: {', '.join(sites)}")
    return dict(row)


def model_info(model: dict) -> dict:
    return {"model_id": model["model_id"], "model_version": model["model_version"],
            "algorithm": model["algorithm"], "target_data_type": model["target_data_type"],
            "trained_until": model["train_end"], "metrics_test": model["metrics_test"]}


def get_predictions(connection: Connection, site_id: str, algorithm: str | None, model_version: str | None,
                    start: date | None, end: date | None) -> dict:
    check_dates(start, end)
    model = find_model(connection, site_id, algorithm, model_version)
    rows = connection.execute(text("""
        SELECT p.issued_for_date, p.based_on_date, p.predicted_m3s, p.actual_m3s, b.predicted_m3s AS persistence_m3s
        FROM ml.predictions p
        LEFT JOIN ml.predictions b ON b.model_version = p.model_version AND b.site_id = p.site_id
             AND b.issued_for_date = p.issued_for_date AND b.algorithm = 'persistence'
        WHERE p.model_version = :version AND p.site_id = :site AND p.algorithm = :algorithm
          AND p.issued_for_date >= COALESCE(CAST(:start AS date), '-infinity')
          AND p.issued_for_date <= COALESCE(CAST(:end AS date), 'infinity')
        ORDER BY p.issued_for_date"""),
        {"version": model["model_version"], "site": site_id, "algorithm": model["algorithm"],
         "start": start, "end": end}).mappings().all()
    return {"site_id": site_id, "model": model_info(model), "split": "test", "count": len(rows),
            "values": [dict(r) for r in rows]}


@lru_cache(maxsize=16)
def load_model(model_file: str):
    """Load a trained model once and keep it in memory (models are a few MB)."""
    path = (PROJECT_ROOT / model_file).resolve()
    if PROJECT_ROOT.resolve() not in path.parents or not path.exists():
        raise ServiceUnavailableError(f"Model file {model_file} is missing - run ai-ml/forecasting/train_next_day.py.")
    return joblib.load(path)


def preload_production_models(connection: Connection) -> list[str]:
    """Load every site's selected model into memory at startup, so the first forecast is not slow."""
    rows = connection.execute(text("""
        SELECT site_id, model_file FROM ml.model_runs m
        WHERE selected AND model_version = (SELECT MAX(model_version) FROM ml.model_runs WHERE site_id = m.site_id)
        ORDER BY site_id""")).mappings().all()
    loaded = []
    for row in rows:
        try:
            load_model(row["model_file"])
            loaded.append(row["site_id"])
        except ServiceUnavailableError:
            pass   # reported by the health check
    return loaded


def predict_discharge(connection: Connection, site_id: str, based_on_date: date | None) -> dict:
    model = find_model(connection, site_id)
    if not SAFE_NAME.match(site_id):
        raise BadRequestError("Invalid site id.")
    table = f"gold.features_next_day_{site_id}"   # site_id is checked above and has a model row

    if based_on_date is None:
        based_on_date = connection.execute(text(f"SELECT MAX(obs_date) FROM {table}")).scalar()
    row = connection.execute(text(f"SELECT * FROM {table} WHERE obs_date = :d"), {"d": based_on_date}).mappings().first()
    if row is None:
        first, last = connection.execute(text(f"SELECT MIN(obs_date), MAX(obs_date) FROM {table}")).one()
        raise NotFoundError(f"No input data for {site_id} on {based_on_date}. Available: {first} to {last}.")

    features = model["features"] if isinstance(model["features"], list) else json.loads(model["features"])
    inputs = pd.DataFrame([{name: row[name] for name in features}], columns=features)
    predicted_change = float(load_model(model["model_file"]).predict(inputs)[0])
    today = float(row["q_t"])
    actual = row["target_q_next_m3s"]

    return {
        "site_id": site_id,
        "based_on_date": based_on_date,
        "issued_for_date": based_on_date + timedelta(days=1),
        "predicted_m3s": round(max(today + predicted_change, 0.0), 1),   # flow cannot be negative
        "persistence_m3s": round(today, 1),
        "actual_m3s": None if actual is None or np.isnan(actual) else round(float(actual), 1),
        "actual_data_type": row["target_data_type"],
        "input_data_type": row["input_data_type"],
        "within_training_period": based_on_date <= model["train_end"],
        "model": model_info(model),
        "generated_at": datetime.now(timezone.utc),
    }
