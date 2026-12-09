"""
Daily river data for one site from the cleaned (Silver) tables.

GloFAS sites return modelled discharge (consolidated reanalysis, then operational values
for recent days); WAPDA sites return measured inflow, outflow or reservoir level. Every
value carries its own data_type, its quality flags and the was_filled marker from cleaning.
"""

from datetime import date

from sqlalchemy import Connection, text

from app.services import BadRequestError, NotFoundError
from app.services.stations import site_kind

# site kind -> table and, per variable: (value column, unit, was-filled column, {flag name: flag column})
SOURCES = {
    "glofas": ("silver.discharge_daily", {
        "discharge": ("discharge_m3s", "m3/s", "was_filled",
                      {"flatline": "flag_flatline", "jump": "flag_jump", "zero_flow": "flag_zero_flow",
                       "low_flow": "flag_low_flow"}),
    }),
    "wapda": ("silver.observed_daily_wapda", {
        "inflow": ("inflow_m3s", "m3/s", "inflow_m3s_filled",
                   {"entry_error": "inflow_m3s_entry_error", "jump": "flag_jump"}),
        "outflow": ("outflow_m3s", "m3/s", "outflow_m3s_filled", {"entry_error": "outflow_m3s_entry_error"}),
        "reservoir_level": ("reservoir_level_m", "m", "reservoir_level_m_filled",
                            {"entry_error": "reservoir_level_m_entry_error"}),
    }),
}
DEFAULT_VARIABLE = {"glofas": "discharge", "wapda": "inflow"}


def check_dates(start: date | None, end: date | None) -> None:
    if start and end and start > end:
        raise BadRequestError(f"start ({start}) is after end ({end}).")


def get_observations(connection: Connection, site_id: str, variable: str | None,
                     start: date | None, end: date | None) -> dict:
    check_dates(start, end)
    kind = site_kind(connection, site_id)
    table, variables = SOURCES[kind]
    variable = variable or DEFAULT_VARIABLE[kind]
    if variable not in variables:
        raise BadRequestError(f"'{variable}' is not available for {site_id}. Choose one of: {', '.join(variables)}")
    column, unit, filled_column, flags = variables[variable]

    # Table and column names come from the fixed SOURCES dictionary above, never from the user.
    flag_sql = ", ".join(f"{c} AS {name}" for name, c in flags.items())
    rows = connection.execute(text(f"""
        SELECT obs_date, {column} AS value, {filled_column} AS was_filled, data_type, source, {flag_sql}
        FROM {table}
        WHERE location_id = :site AND {column} IS NOT NULL
          AND obs_date >= COALESCE(CAST(:start AS date), '-infinity') AND obs_date <= COALESCE(CAST(:end AS date), 'infinity')
        ORDER BY obs_date"""), {"site": site_id, "start": start, "end": end}).mappings().all()
    if not rows:
        raise NotFoundError(f"No {variable} data for {site_id} between {start or 'the start'} and {end or 'the end'}.")

    values = [{"date": r["obs_date"], "value": r["value"], "was_filled": bool(r["was_filled"]),
               "data_type": r["data_type"], "flags": [name for name in flags if r[name]]} for r in rows]

    # A GloFAS series switches from reanalysis to operational values: report each part.
    data_types: dict[str, dict] = {}
    for r in rows:
        part = data_types.setdefault(r["data_type"], {"first_date": r["obs_date"], "last_date": r["obs_date"],
                                                      "days": 0, "source": r["source"]})
        part["last_date"], part["days"] = r["obs_date"], part["days"] + 1
    main = max(data_types, key=lambda t: data_types[t]["days"])
    return {"site_id": site_id, "variable": variable, "unit": unit, "data_type": main, "data_types": data_types,
            "source": data_types[main]["source"], "count": len(values), "values": values}
