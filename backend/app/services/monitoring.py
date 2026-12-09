"""
Monitoring (Stage 9): latest data-quality checks, model-performance checks and the most
recent live forecasts, as written by monitor_data_quality.py and monitor_models.py.
"""

from sqlalchemy import Connection, text


def _table_exists(connection: Connection, name: str) -> bool:
    return connection.execute(text("SELECT to_regclass(:t)"), {"t": name}).scalar() is not None


def get_monitoring(connection: Connection) -> dict:
    result = {"data_quality": {"checked_at": None, "overall": "no_data", "checks": []},
              "model_performance": {"checked_at": None, "overall": "no_data", "checks": []},
              "recent_forecasts": []}

    if _table_exists(connection, "ml.data_quality_checks"):
        checks = connection.execute(text("""
            SELECT checked_at, source, check_name, status, value, message FROM ml.data_quality_checks
            WHERE checked_at = (SELECT MAX(checked_at) FROM ml.data_quality_checks)
            ORDER BY CASE status WHEN 'fail' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, source, check_name""")).mappings().all()
        if checks:
            statuses = {c["status"] for c in checks}
            result["data_quality"] = {
                "checked_at": checks[0]["checked_at"],
                "overall": "fail" if "fail" in statuses else "warning" if "warning" in statuses else "ok",
                "checks": [dict(c) for c in checks]}

    if _table_exists(connection, "ml.performance_checks"):
        checks = connection.execute(text("""
            SELECT checked_at, site_id, model_id, window_days, scored, first_day, last_day, actual_data_types,
                   mae, rmse, persistence_rmse, skill_vs_persistence, status, message
            FROM ml.performance_checks
            WHERE checked_at = (SELECT MAX(checked_at) FROM ml.performance_checks)
            ORDER BY site_id, window_days""")).mappings().all()
        if checks:
            statuses = {c["status"] for c in checks}
            result["model_performance"] = {
                "checked_at": checks[0]["checked_at"],
                "overall": "warning" if "warning" in statuses else "ok" if "ok" in statuses else "no_data",
                "checks": [dict(c) for c in checks]}

    if _table_exists(connection, "ml.forecast_log"):
        result["recent_forecasts"] = [dict(r) for r in connection.execute(text("""
            SELECT f.site_id, f.based_on_date, f.issued_for_date, f.model_id, f.predicted_m3s, f.persistence_m3s,
                   f.input_data_type, f.mode, f.issued_at
            FROM ml.forecast_log f
            WHERE f.mode = 'live'
            ORDER BY f.issued_at DESC, f.site_id LIMIT 15""")).mappings()]
    return result
