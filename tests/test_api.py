"""
API tests (Stage 6). They call the real API against the real `hydro` database,
so PostgreSQL must be running and Stages 1-5 must have been run.

Run from the HydroAI folder:
    python -m pytest tests -v
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["database"] is True


def test_stations_label_data_types():
    stations = {s["site_id"]: s for s in client.get("/api/v1/stations").json()}
    assert stations["kalabagh"]["data_type"] == "modelled_reanalysis"
    assert stations["tarbela"]["data_type"] == "observed_gauge"
    assert stations["kalabagh"]["has_forecast_model"] and stations["tarbela"]["has_forecast_model"]
    assert "reservoir_level" in stations["tarbela"]["variables"]


def test_observations_glofas_and_wapda():
    glofas = client.get("/api/v1/observations", params={"site_id": "kalabagh", "start": "2010-07-25",
                                                        "end": "2010-08-05"}).json()
    assert glofas["data_type"] == "modelled_reanalysis" and glofas["unit"] == "m3/s" and glofas["count"] == 12
    switch = client.get("/api/v1/observations", params={"site_id": "kalabagh", "start": "2025-05-30",
                                                        "end": "2025-06-02"}).json()
    assert [v["data_type"] for v in switch["values"]] == ["modelled_reanalysis"] * 2 + ["modelled_operational"] * 2
    assert set(switch["data_types"]) == {"modelled_reanalysis", "modelled_operational"}
    level = client.get("/api/v1/observations", params={"site_id": "tarbela", "variable": "reservoir_level",
                                                       "start": "2018-08-21", "end": "2018-08-21"}).json()
    value = level["values"][0]
    assert level["data_type"] == "observed_gauge"
    assert value["was_filled"] and "entry_error" in value["flags"]      # the 1150 ft typo, repaired
    assert abs(value["value"] - 1550 * 0.3048) < 0.01
    inflow = client.get("/api/v1/observations", params={"site_id": "tarbela", "start": "2018-08-21",
                                                        "end": "2018-08-21"}).json()["values"][0]
    assert not inflow["was_filled"] and inflow["flags"] == []           # the level typo does not touch inflow


@pytest.mark.parametrize("params, status", [
    ({"site_id": "nowhere"}, 404),
    ({"site_id": "kalabagh", "variable": "reservoir_level"}, 400),
    ({"site_id": "kalabagh", "start": "2020-01-02", "end": "2020-01-01"}, 400),
    ({"site_id": "kalabagh", "start": "not-a-date"}, 422),
])
def test_observation_errors(params, status):
    response = client.get("/api/v1/observations", params=params)
    assert response.status_code == status
    assert "detail" in response.json()


def test_rainfall_catchment_average():
    body = client.get("/api/v1/rainfall", params={"site_id": "tarbela", "start": "2022-08-01",
                                                  "end": "2022-08-31"}).json()
    assert body["points_used"] == ["besham", "gilgit", "leh", "skardu"]
    assert body["count"] == 31 and body["data_type"] == "modelled_reanalysis"
    assert client.get("/api/v1/rainfall", params={"site_id": "x", "point_id": "y"}).status_code == 400


def test_stored_predictions_are_test_period():
    body = client.get("/api/v1/predictions", params={"site_id": "kalabagh"}).json()
    assert body["split"] == "test" and body["count"] > 1900          # 2020-01 to 2025-05 (consolidated GloFAS)
    assert body["values"][-1]["issued_for_date"] <= "2025-05-31"     # never scored on operational values
    assert body["values"][0]["issued_for_date"] > body["model"]["trained_until"]
    assert "not a validated flood-warning system" in body["disclaimer"]


def test_predict_discharge_latest_and_fixed_date():
    latest = client.post("/api/v1/predictions/discharge", json={"site_id": "kalabagh"}).json()
    assert latest["based_on_date"] >= "2026-11-01"                       # recent operational data
    assert latest["input_data_type"] == "modelled_operational"
    assert latest["predicted_m3s"] > 0
    # The latest input day is limited by ERA5 (~5 days late); the next day's GloFAS value may already exist
    # and is then an OPERATIONAL value, never a reanalysis or gauge value.
    if latest["actual_m3s"] is not None:
        assert latest["actual_data_type"] == "modelled_operational"

    stored = client.get("/api/v1/predictions", params={"site_id": "tarbela", "start": "2023-07-24",
                                                       "end": "2023-07-24"}).json()["values"][0]
    live = client.post("/api/v1/predictions/discharge",
                       json={"site_id": "tarbela", "based_on_date": "2023-07-23"}).json()
    assert abs(live["predicted_m3s"] - stored["predicted_m3s"]) < 0.5    # same model, same answer
    assert live["actual_data_type"] == "observed_gauge" and live["within_training_period"] is False

    assert client.post("/api/v1/predictions/discharge", json={"site_id": "mangla"}).status_code == 404
    assert client.post("/api/v1/predictions/discharge",
                       json={"site_id": "kalabagh", "based_on_date": "1990-01-01"}).status_code == 404


def test_models_quality_history():
    models = client.get("/api/v1/models", params={"site_id": "kalabagh"}).json()
    assert len(models) == 3 and sum(m["selected"] for m in models) == 1
    quality = client.get("/api/v1/quality/summary").json()
    assert len(quality["wapda_entry_errors"]) == 4
    history = client.get("/api/v1/pipeline/history").json()
    assert {"Train models", "Build Gold layer (features)"} <= {e["step"] for e in history}


def test_anomalies_and_maps_and_status():
    errors = client.get("/api/v1/anomalies", params={"flag": "entry_error", "method": "rules"}).json()
    assert errors["count"] == 4
    forest = client.get("/api/v1/anomalies", params={"method": "isolation_forest", "site_id": "kalabagh"}).json()
    assert forest["count"] > 50 and forest["anomalies"][0]["score"] is not None
    assert forest["flood_comparison"]["kalabagh"]["times_more_than_chance"] > 1
    floods = client.get("/api/v1/flood-maps").json()
    layers = {f["properties"]["layer"] for f in floods["features"]}
    assert layers == {"flood_extent", "flood_event"}
    assert client.get("/api/v1/catchments").json()["features"]
    status = client.get("/api/v1/pipeline/status").json()
    assert status["database_ok"] and status["latest_model_version"]
    assert {t["layer"] for t in status["tables"]} == {"bronze", "silver", "gold", "ml"}


def test_boundaries_levels_and_disputed_flag():
    provinces = client.get("/api/v1/boundaries?level=province").json()["features"]
    by_name = {f["properties"]["name"]: f["properties"] for f in provinces}
    assert by_name["Punjab"]["disputed"] is False and by_name["Punjab"]["official"] is True
    assert by_name["Gilgit Baltistan"]["disputed"] is True          # as published by OCHA
    assert all(f["properties"]["label_lon"] is not None for f in provinces)
    tehsils = client.get("/api/v1/boundaries?level=tehsil&bbox=71,33,74,35").json()["features"]
    assert tehsils and all(f["properties"]["level"] == "tehsil" for f in tehsils)


def test_union_councils_need_small_bbox_and_are_not_official():
    assert client.get("/api/v1/boundaries?level=union_council").status_code == 400
    assert client.get("/api/v1/boundaries?level=union_council&bbox=60,23,78,37").status_code == 400
    ucs = client.get("/api/v1/boundaries?level=union_council&bbox=73.5,31,74.8,32").json()["features"]
    assert ucs and all(f["properties"]["official"] is False for f in ucs)


def test_tomorrow_forecast_is_labelled_and_traceable():
    response = client.get("/api/v1/forecasts/tomorrow")
    assert response.status_code in (200, 503)          # 503 = live forecast not run yet
    if response.status_code == 503:
        return
    body = response.json()
    assert body["data_type"] == "modelled_forecast"
    assert {s["site_id"] for s in body["sites"]} <= {"kalabagh", "sukkur"}
    assert "tarbela" in body["not_forecast"]
    for site in body["sites"]:
        assert site["steps"][-1]["date"] == site["issued_for_date"]
        assert site["issued_for_date"] > site["based_on_flow_date"]
        assert site["lead_days"] == len(site["steps"])
        assert site["model_id"].startswith(f"next_day_{site['site_id']}_")
    assert "era5_until" in body["weather_inputs"] and "nasa_held" in body["weather_inputs"]
