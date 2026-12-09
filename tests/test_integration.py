"""
Stage 8 integration tests: the whole chain gives consistent answers, and failures are
reported clearly.

Chain:  PostgreSQL (silver/gold/ml) -> trained model file -> API -> (dashboard reads the API)

Run from the HydroAI folder (PostgreSQL running, pipeline and training done):
    python -m pytest tests -v
"""

import json

import joblib
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from app.config import PROJECT_ROOT, get_settings
from app.database.session import get_connection, get_engine
from app.main import app
from app.services import health as health_service
from app.services import predictions as predictions_service

client = TestClient(app)


@pytest.fixture
def db():
    with get_engine().connect() as connection:
        yield connection


def test_api_forecast_equals_model_run_directly(db):
    """The API's forecast = loading the same model file and Gold row by hand."""
    model = db.execute(text("""SELECT * FROM ml.model_runs WHERE site_id = 'kalabagh' AND selected
                               ORDER BY model_version DESC LIMIT 1""")).mappings().one()
    day = "2022-07-01"
    row = pd.read_sql(text("SELECT * FROM gold.features_next_day_kalabagh WHERE obs_date = :d"), db, params={"d": day})
    features = model["features"] if isinstance(model["features"], list) else json.loads(model["features"])
    by_hand = row["q_t"].iloc[0] + joblib.load(PROJECT_ROOT / model["model_file"]).predict(row[features])[0]

    api = client.post("/api/v1/predictions/discharge", json={"site_id": "kalabagh", "based_on_date": day}).json()
    assert api["model"]["model_id"] == model["model_id"]
    assert abs(api["predicted_m3s"] - max(by_hand, 0)) < 0.1


def test_api_observations_equal_database(db):
    expected = db.execute(text("""SELECT obs_date, discharge_m3s FROM silver.discharge_daily
                                  WHERE location_id = 'sukkur' AND obs_date BETWEEN '2010-07-25' AND '2010-08-05'
                                  ORDER BY obs_date""")).all()
    api = client.get("/api/v1/observations", params={"site_id": "sukkur", "start": "2010-07-25",
                                                     "end": "2010-08-05"}).json()["values"]
    assert [(v["date"], round(v["value"], 3)) for v in api] == [(str(d), round(q, 3)) for d, q in expected]


def test_no_score_uses_operational_glofas(db):
    """Training and test scores must never use GloFAS operational values as the 'actual'."""
    bad = db.execute(text("""SELECT COUNT(*) FROM ml.predictions
                             WHERE model_version = (SELECT MAX(model_version) FROM ml.model_runs)
                               AND actual_data_type NOT IN ('modelled_reanalysis', 'observed_gauge')""")).scalar()
    assert bad == 0


def test_health_reports_everything_ok():
    body = client.get("/health").json()
    assert body["status"] == "ok", body["problems"]
    assert all(m["file_present"] for m in body["models"].values())


def test_monitoring_reports_quality_and_performance():
    body = client.get("/api/v1/monitoring").json()
    assert body["data_quality"]["overall"] in ("ok", "warning", "fail")
    assert {c["site_id"] for c in body["model_performance"]["checks"]} >= {"kalabagh", "tarbela"}
    assert all(f["mode"] == "live" for f in body["recent_forecasts"])


# ---- failures are communicated clearly ---------------------------------------------

@pytest.fixture
def wrong_password(monkeypatch):
    """Point the API at the database with a WRONG password, as if the database were unavailable."""
    s = get_settings()
    bad = create_engine(URL.create("postgresql+psycopg", username=s.postgres_user, password="wrong-password",
                                   host=s.postgres_host, port=s.postgres_port, database=s.postgres_db))

    def bad_connection():
        with bad.connect() as connection:
            yield connection

    app.dependency_overrides[get_connection] = bad_connection
    monkeypatch.setattr(health_service, "get_engine", lambda: bad)
    yield
    app.dependency_overrides.clear()
    bad.dispose()


def test_database_down_gives_clear_503(wrong_password):
    response = client.get("/api/v1/stations")
    assert response.status_code == 503
    assert "Database unavailable" in response.json()["detail"]
    health = client.get("/health").json()
    assert health["status"] == "down" and health["database"] is False
    assert "PostgreSQL" in health["problems"][0]


def test_missing_model_file_gives_clear_503(monkeypatch, tmp_path):
    predictions_service.load_model.cache_clear()
    monkeypatch.setattr(predictions_service, "PROJECT_ROOT", tmp_path)   # model files "disappear"
    response = client.post("/api/v1/predictions/discharge", json={"site_id": "kalabagh"})
    predictions_service.load_model.cache_clear()
    assert response.status_code == 503
    assert "missing" in response.json()["detail"] and "train_next_day.py" in response.json()["detail"]


def test_bad_input_gives_clear_messages():
    unknown = client.get("/api/v1/observations", params={"site_id": "atlantis"})
    assert unknown.status_code == 404 and "Known sites" in unknown.json()["detail"]
    bad_date = client.post("/api/v1/predictions/discharge", json={"site_id": "kalabagh", "based_on_date": "31-12-2025"})
    assert bad_date.status_code == 422
