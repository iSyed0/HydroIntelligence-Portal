"""
Health check: can the API do its job right now?

Checks, each reported separately so a problem is easy to locate:
database      PostgreSQL reachable and the hydro database answers
models        every selected model of the latest version has its .joblib file on disk
data          the newest day of each main input, so stale data is visible
Overall status: "ok" (all fine), "degraded" (API works but something is missing or old),
"down" (the database cannot be reached - almost nothing works).
"""

from datetime import date

from sqlalchemy import text
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.config import PROJECT_ROOT
from app.database.session import get_engine

STALE_AFTER_DAYS = 14   # input data older than this is reported as stale

FRESHNESS_SQL = {
    "glofas_discharge": "SELECT MAX(obs_date) FROM silver.discharge_daily",
    "era5_weather": "SELECT MAX(obs_date) FROM silver.weather_era5_daily",
    "nasa_weather": "SELECT MAX(obs_date) FROM silver.weather_nasa_daily",
    "wapda_observed": "SELECT MAX(obs_date) FROM silver.observed_daily_wapda",
    "forecast_inputs_kalabagh": "SELECT MAX(obs_date) FROM gold.features_next_day_kalabagh",
}


def check_health() -> dict:
    problems: list[str] = []
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
            models = connection.execute(text("""
                SELECT site_id, model_id, model_file FROM ml.model_runs
                WHERE selected AND model_version = (SELECT MAX(model_version) FROM ml.model_runs)
                ORDER BY site_id""")).mappings().all()
            freshness = {name: connection.execute(text(sql)).scalar() for name, sql in FRESHNESS_SQL.items()}
    except OperationalError:
        return {"status": "down", "database": False, "models": {}, "data_last_date": {},
                "problems": ["Database unreachable - is PostgreSQL running and is HydroAI/.env correct?"]}
    except ProgrammingError as error:   # a table is missing: a pipeline step has not run yet
        return {"status": "degraded", "database": True, "models": {}, "data_last_date": {},
                "problems": [f"A data table is missing - run the pipeline (scripts/run_pipeline.py). {error.orig}"]}

    model_files = {}
    for m in models:
        present = (PROJECT_ROOT / m["model_file"]).exists()
        model_files[m["site_id"]] = {"model_id": m["model_id"], "file_present": present}
        if not present:
            problems.append(f"Model file missing for {m['site_id']}: {m['model_file']} - retrain the models.")
    if not models:
        problems.append("No trained models - run ai-ml/forecasting/train_next_day.py.")

    today = date.today()
    for name, last in freshness.items():
        if last is None:
            problems.append(f"No data in {name}.")
        elif name != "wapda_observed" and (today - last).days > STALE_AFTER_DAYS:
            problems.append(f"{name} is {(today - last).days} days old (last day {last}) - run the pipeline.")

    return {"status": "ok" if not problems else "degraded", "database": True, "models": model_files,
            "data_last_date": freshness, "problems": problems}
