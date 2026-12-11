"""
HydroAI - Airflow DAGs (Stage 9)
================================

hydroai_daily     every day 10:30 Pakistan time - routine data refresh and forecasting:
                  download recent data -> load -> Silver -> Gold -> data-quality checks
                  -> log forecasts + monitor model performance.
                  (Runs 30 minutes after the Windows Task Scheduler job, so the two never
                  write the same raw files at the same time.)
hydroai_retrain   every Sunday 11:30 Pakistan time - model retraining, kept SEPARATE from the
                  routine run: train models (tracked in MLflow) -> anomaly detection ->
                  monitoring with the new production models.

Each step runs the same script as scripts/run_pipeline.py, with the pipeline's own Python
environment (/opt/hydroai-venv). A failed step stops the steps after it.
"""

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT = "/opt/hydroai"
PY = f"cd {PROJECT} && /opt/hydroai-venv/bin/python"
INGEST = "data-engineering/ingestion"
TZ = pendulum.timezone("Asia/Karachi")
DEFAULTS = {"retries": 1, "retry_delay": pendulum.duration(minutes=10)}


def step(task_id: str, command: str) -> BashOperator:
    return BashOperator(task_id=task_id, bash_command=f"{PY} {command}")


with DAG(
    dag_id="hydroai_daily",
    description="Routine HydroAI refresh: recent data, layers, data quality, forecasts, monitoring",
    schedule="30 10 * * *",
    start_date=pendulum.datetime(2026, 12, 1, tz=TZ),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULTS,
    tags=["hydroai", "routine"],
) as daily:
    year_start = "$(date +%Y)-01-01"
    yesterday = "$(date -d yesterday +%F)"
    downloads = [
        step("download_glofas_operational", f"{INGEST}/fetch_glofas_discharge.py --product operational"),
        step("download_era5", f"{INGEST}/fetch_openmeteo_weather.py --start {year_start} --end {yesterday}"),
        step("download_nasa_power", f"{INGEST}/fetch_nasa_power.py --start {year_start} --end {yesterday}"),
        step("download_forecasts", f"{INGEST}/fetch_forecasts.py"),
    ]
    prune = step("prune_superseded_downloads",
                 "-c \"import sys; sys.path.insert(0, 'scripts'); import run_pipeline as r; "
                 "print('moved', r.prune_superseded_downloads())\"")
    load_glofas = step("load_glofas", f"{INGEST}/load_discharge_to_db.py")
    load_era5 = step("load_era5", f"{INGEST}/load_weather_to_db.py")
    load_nasa = step("load_nasa_power", f"{INGEST}/load_nasa_power_to_db.py")
    silver = step("build_silver", "data-engineering/transformation/build_silver.py")
    gold = step("build_gold", "data-engineering/feature_engineering/build_gold.py")
    quality = step("monitor_data_quality", "data-engineering/validation/monitor_data_quality.py")
    monitor = step("forecast_and_monitor_models", "ai-ml/monitoring/monitor_models.py")
    tomorrow = step("live_forecast_tomorrow", "ai-ml/forecasting/live_forecast.py")

    downloads >> prune >> load_glofas >> load_era5 >> load_nasa >> silver >> gold >> quality >> monitor >> tomorrow


with DAG(
    dag_id="hydroai_retrain",
    description="Weekly HydroAI retraining: models (MLflow), anomalies, monitoring",
    schedule="30 11 * * 0",
    start_date=pendulum.datetime(2026, 12, 1, tz=TZ),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULTS,
    tags=["hydroai", "retraining"],
) as retrain:
    train = step("train_models", "ai-ml/forecasting/train_next_day.py")
    anomalies = step("detect_anomalies", "ai-ml/anomaly_detection/detect_anomalies.py")
    backtest = step("backtest_live_forecast", "ai-ml/forecasting/backtest_live.py")
    monitor_new = step("forecast_and_monitor_models", "ai-ml/monitoring/monitor_models.py")
    train >> anomalies >> backtest >> monitor_new
