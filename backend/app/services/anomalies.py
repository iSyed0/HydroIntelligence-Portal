"""
Anomalies - unusual days, found by two methods:

rules             quality flags from Stage 2 cleaning (build_silver.py): sudden jumps,
                  flatlines, zero/low flow, WAPDA typing errors.
isolation_forest  unsupervised machine learning (ai-ml/anomaly_detection/detect_anomalies.py),
                  latest model version, with a plain-language reason and whether the day falls
                  inside a recorded GDACS flood event (research question 3).
"""

import json
from datetime import date

from sqlalchemy import Connection, text

from app.config import PROJECT_ROOT
from app.services import BadRequestError
from app.services.observations import check_dates

METHODS = {
    "rules": "Rule-based quality flags from data cleaning (build_silver.py).",
    "isolation_forest": "Isolation Forest (scikit-learn) on flow level, 1/3-day change, seasonal deviation and "
                        "catchment rain; 1 % most unusual days per site (detect_anomalies.py).",
}

DESCRIPTIONS = {
    "jump": "Flow more than doubled or halved in one day (often a real flood rise - check before discarding)",
    "flatline": "Identical value 5+ days in a row (GloFAS values are rounded, so short flatlines can be artefacts)",
    "zero_flow": "Zero flow on a large river - almost certainly a model artefact",
    "low_flow": "Flow below 50 m3/s on the Indus main stem - unusually low",
    "entry_error": "Published value was an obvious typing error; replaced from neighbouring days "
                   "(original kept in public.observed_daily)",
}

RULES_SQL = """
    SELECT d.location_id AS site_id, d.obs_date, 'rules' AS method, f.flag, d.discharge_m3s AS value, d.data_type,
           NULL::double precision AS score, NULL::boolean AS in_flood_event, NULL AS reason
    FROM silver.discharge_daily d
    CROSS JOIN LATERAL (VALUES ('flatline', d.flag_flatline), ('jump', d.flag_jump),
                               ('zero_flow', d.flag_zero_flow), ('low_flow', d.flag_low_flow)) AS f(flag, raised)
    WHERE f.raised
    UNION ALL
    SELECT w.location_id, w.obs_date, 'rules', f.flag, f.value, w.data_type, NULL, NULL, NULL
    FROM silver.observed_daily_wapda w
    CROSS JOIN LATERAL (VALUES ('entry_error', w.flag_entry_error, CAST(NULL AS double precision)),
                               ('jump', w.flag_jump, w.inflow_m3s)) AS f(flag, raised, value)
    WHERE f.raised
"""

FOREST_SQL = """
    SELECT site_id, obs_date, 'isolation_forest' AS method, 'isolation_forest' AS flag, value_m3s AS value,
           data_type, anomaly_score AS score, in_gdacs_event AS in_flood_event, reason
    FROM ml.anomalies
    WHERE model_version = (SELECT MAX(model_version) FROM ml.anomalies)
"""


def forest_available(connection: Connection) -> bool:
    return connection.execute(text("SELECT to_regclass('ml.anomalies')")).scalar() is not None


def flood_comparison() -> dict | None:
    """Per-site comparison with GDACS floods from the latest anomaly run's metrics file."""
    files = sorted((PROJECT_ROOT / "outputs" / "metrics").glob("anomalies_*.json"))
    return json.loads(files[-1].read_text(encoding="utf-8"))["sites"] if files else None


def get_anomalies(connection: Connection, site_id: str | None, flag: str | None, method: str | None,
                  start: date | None, end: date | None, limit: int) -> dict:
    check_dates(start, end)
    if flag and flag not in DESCRIPTIONS:
        raise BadRequestError(f"Unknown flag '{flag}'. Choose one of: {', '.join(DESCRIPTIONS)}")
    parts = []
    if method in (None, "rules"):
        parts.append(RULES_SQL)
    if method in (None, "isolation_forest") and forest_available(connection):
        parts.append(FOREST_SQL)
    if not parts:
        return {"method": METHODS.get(method, ""), "count": 0, "anomalies": [], "flood_comparison": None}

    rows = connection.execute(text(f"""
        SELECT * FROM ({" UNION ALL ".join(parts)}) a
        WHERE (CAST(:site AS text) IS NULL OR a.site_id = :site)
          AND (CAST(:flag AS text) IS NULL OR a.flag = :flag)
          AND a.obs_date >= COALESCE(CAST(:start AS date), '-infinity')
          AND a.obs_date <= COALESCE(CAST(:end AS date), 'infinity')
        ORDER BY a.obs_date DESC, a.site_id
        LIMIT :limit"""), {"site": site_id, "flag": flag, "start": start, "end": end, "limit": limit}).mappings().all()

    anomalies = [{
        "site_id": r["site_id"], "date": r["obs_date"], "method": r["method"], "flag": r["flag"],
        "value": r["value"], "data_type": r["data_type"], "score": r["score"], "in_flood_event": r["in_flood_event"],
        "description": r["reason"].capitalize() if r["reason"] else DESCRIPTIONS[r["flag"]],
    } for r in rows]
    label = " + ".join(METHODS[m] for m in (["rules", "isolation_forest"] if method is None else [method]))
    return {"method": label, "count": len(anomalies), "anomalies": anomalies,
            "flood_comparison": flood_comparison() if method in (None, "isolation_forest") else None}
