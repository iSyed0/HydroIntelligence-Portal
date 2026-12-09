"""
Pipeline status: what is in each layer of the database and how fresh it is.
"""

from datetime import datetime, timezone

from sqlalchemy import Connection, text

from app.config import PROJECT_ROOT

# (table, layer, date column or None, load-time column or None)
TABLES = [
    ("public.discharge_daily", "bronze", "obs_date", "loaded_at"),
    ("public.weather_daily", "bronze", "obs_date", "loaded_at"),
    ("public.nasa_power_daily", "bronze", "obs_date", "loaded_at"),
    ("public.observed_daily", "bronze", "obs_date", "loaded_at"),
    ("public.flood_events", "bronze", "start_date", None),
    ("public.flood_extents", "bronze", "period_end", None),
    ("public.catchments", "bronze", None, None),
    ("public.rivers", "bronze", None, None),
    ("silver.discharge_daily", "silver", "obs_date", None),
    ("silver.observed_daily_wapda", "silver", "obs_date", None),
    ("silver.weather_era5_daily", "silver", "obs_date", None),
    ("silver.weather_nasa_daily", "silver", "obs_date", None),
    ("gold.features_next_day_kalabagh", "gold", "obs_date", None),
    ("gold.features_next_day_sukkur", "gold", "obs_date", None),
    ("gold.features_next_day_tarbela", "gold", "obs_date", None),
    ("ml.model_runs", "ml", None, "created_at"),
    ("ml.predictions", "ml", "issued_for_date", None),
    ("ml.anomalies", "ml", "obs_date", "created_at"),
]


def get_pipeline_status(connection: Connection) -> dict:
    tables = []
    for table, layer, date_column, loaded_column in TABLES:   # names come from the fixed list above
        if connection.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
            continue   # layer not built yet
        first = f"MIN({date_column})" if date_column else "NULL"
        last = f"MAX({date_column})" if date_column else "NULL"
        loaded = f"MAX({loaded_column})" if loaded_column else "NULL"
        row = connection.execute(text(f"SELECT COUNT(*) AS rows, {first} AS first_date, {last} AS last_date, "
                                      f"{loaded} AS last_loaded_at FROM {table}")).mappings().one()
        tables.append({"table": table, "layer": layer, **row})

    gold_built = connection.execute(text("SELECT MAX(built_at) FROM gold.feature_catalogue")).scalar() \
        if connection.execute(text("SELECT to_regclass('gold.feature_catalogue')")).scalar() else None
    latest_model = connection.execute(text(
        "SELECT model_version, MAX(created_at) AS trained_at FROM ml.model_runs "
        "GROUP BY model_version ORDER BY model_version DESC LIMIT 1")).mappings().first()
    reports = sorted((PROJECT_ROOT / "outputs" / "quality_reports").glob("*.json"),
                     key=lambda p: p.stat().st_mtime)
    return {
        "database_ok": True,
        "tables": tables,
        "gold_built_at": gold_built,
        "latest_model_version": latest_model["model_version"] if latest_model else None,
        "latest_model_trained_at": latest_model["trained_at"] if latest_model else None,
        "latest_quality_report": reports[-1].name if reports else None,
        "checked_at": datetime.now(timezone.utc),
    }
