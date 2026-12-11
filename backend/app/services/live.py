"""
Live forecast for tomorrow (written by ai-ml/forecasting/live_forecast.py).

get_tomorrow   the newest run: for each site the step-by-step path from the last real GloFAS flow
               to tomorrow, GloFAS's own forecast for the same days, the weather inputs used, the
               backtest scores (test years, ERA5 weather = best case) and the live track record
               (earlier "tomorrow" forecasts scored against GloFAS operational flow once it arrived).
"""

import json

from sqlalchemy import Connection, text

from app.config import PROJECT_ROOT
from app.services import ServiceUnavailableError

BACKTEST_FILE = PROJECT_ROOT / "outputs" / "metrics" / "live_backtest.json"


def _backtest() -> dict | None:
    try:
        return json.loads(BACKTEST_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _track_record(connection: Connection) -> dict:
    """Earlier 'tomorrow' forecasts (issued_for = run_date + 1) whose actual flow has arrived."""
    rows = connection.execute(text("""
        SELECT f.site_id, f.run_date, f.issued_for_date, f.predicted_m3s, f.based_on_flow_m3s, f.glofas_forecast_m3s,
               d.discharge_m3s AS actual_m3s
        FROM ml.live_forecasts f
        JOIN silver.discharge_daily d ON d.location_id = f.site_id AND d.obs_date = f.issued_for_date
        WHERE f.issued_for_date = f.run_date + 1 AND d.data_type = 'modelled_operational'
        ORDER BY f.issued_for_date DESC""")).mappings().all()
    out = {}
    for site in sorted({r["site_id"] for r in rows}):
        g = [r for r in rows if r["site_id"] == site][:30]
        n = len(g)
        mae = sum(abs(r["predicted_m3s"] - r["actual_m3s"]) for r in g) / n
        mae_p = sum(abs(r["based_on_flow_m3s"] - r["actual_m3s"]) for r in g) / n
        gl = [r for r in g if r["glofas_forecast_m3s"] is not None]
        out[site] = {
            "scored": n, "first_day": g[-1]["issued_for_date"], "last_day": g[0]["issued_for_date"],
            "mae_m3s": round(mae, 1), "persistence_mae_m3s": round(mae_p, 1),
            "skill_vs_persistence": round(1 - mae / mae_p, 4) if mae_p else None,
            "glofas_mae_m3s": round(sum(abs(r["glofas_forecast_m3s"] - r["actual_m3s"]) for r in gl) / len(gl), 1) if gl else None,
            "actual_data_type": "modelled_operational"}
    return out


def get_tomorrow(connection: Connection) -> dict:
    if connection.execute(text("SELECT to_regclass('ml.live_forecasts')")).scalar() is None:
        raise ServiceUnavailableError("No live forecast yet - run ai-ml/forecasting/live_forecast.py "
                                      "(after data-engineering/ingestion/fetch_forecasts.py).")
    rows = connection.execute(text("""
        SELECT * FROM ml.live_forecasts WHERE run_date = (SELECT MAX(run_date) FROM ml.live_forecasts)
        ORDER BY site_id, issued_for_date""")).mappings().all()
    if not rows:
        raise ServiceUnavailableError("The live forecast table is empty - run ai-ml/forecasting/live_forecast.py.")
    backtest = _backtest()
    sites = {}
    for r in rows:
        s = sites.setdefault(r["site_id"], {
            "site_id": r["site_id"], "based_on_flow_date": r["based_on_flow_date"],
            "based_on_flow_m3s": r["based_on_flow_m3s"], "model_id": r["model_id"], "model_version": r["model_version"],
            "steps": []})
        s["steps"].append({"date": r["issued_for_date"], "lead_days": r["lead_days"],
                           "predicted_m3s": r["predicted_m3s"], "glofas_forecast_m3s": r["glofas_forecast_m3s"]})
    run_date = rows[0]["run_date"]
    for s in sites.values():
        last = s["steps"][-1]
        s.update(issued_for_date=last["date"], predicted_m3s=last["predicted_m3s"],
                 glofas_forecast_m3s=last["glofas_forecast_m3s"], lead_days=last["lead_days"],
                 backtest=(backtest or {}).get("sites", {}).get(s["site_id"], {}).get(f"lead_{last['lead_days']}"))
    weather = rows[0]["weather_inputs"]
    return {
        "run_date": run_date,
        "data_type": "modelled_forecast",
        "weather_inputs": weather if isinstance(weather, dict) else json.loads(weather),
        "backtest_note": (backtest or {}).get("weather"),
        "backtest_period": (backtest or {}).get("test_period"),
        "sites": list(sites.values()),
        "track_record": _track_record(connection),
        "not_forecast": {"tarbela": "WAPDA's published measurements end on 19 Dec 2024, so there is no recent flow to start from."},
    }
