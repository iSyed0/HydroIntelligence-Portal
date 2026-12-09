"""
Sites the API knows about.

Two kinds, kept clearly apart:
- GloFAS sites (public.stations): points on the GloFAS model grid. MODELLED, not gauges.
- WAPDA sites (public.gauge_sites): real measuring sites. OBSERVED.
"""

from sqlalchemy import Connection, text

from app.services import NotFoundError

GLOFAS_SQL = text("""
SELECT s.station_id AS site_id, s.name, ST_Y(s.geom) AS latitude, ST_X(s.geom) AS longitude,
       c.area_km2, d.first_date, d.last_date, d.source
FROM public.stations s
LEFT JOIN public.catchments c ON c.site_id = s.station_id
LEFT JOIN (SELECT location_id, MIN(obs_date) AS first_date, MAX(obs_date) AS last_date, MIN(source) AS source
           FROM silver.discharge_daily GROUP BY location_id) d ON d.location_id = s.station_id
ORDER BY s.station_id
""")

WAPDA_SQL = text("""
SELECT g.site_id, g.name, g.river, g.operator, g.location_note,
       ST_Y(g.geom) AS latitude, ST_X(g.geom) AS longitude, c.area_km2,
       w.first_date, w.last_date, w.source, w.has_inflow, w.has_outflow, w.has_level
FROM public.gauge_sites g
LEFT JOIN public.catchments c ON c.site_id = g.site_id
LEFT JOIN (SELECT location_id, MIN(obs_date) AS first_date, MAX(obs_date) AS last_date, MIN(source) AS source,
                  BOOL_OR(inflow_m3s IS NOT NULL) AS has_inflow, BOOL_OR(outflow_m3s IS NOT NULL) AS has_outflow,
                  BOOL_OR(reservoir_level_m IS NOT NULL) AS has_level
           FROM silver.observed_daily_wapda GROUP BY location_id) w ON w.location_id = g.site_id
ORDER BY g.site_id
""")


def sites_with_models(connection: Connection) -> set[str]:
    return set(connection.execute(text("SELECT DISTINCT site_id FROM ml.model_runs")).scalars())


def list_stations(connection: Connection) -> list[dict]:
    modelled = sites_with_models(connection)
    stations = []
    for row in connection.execute(GLOFAS_SQL).mappings():
        stations.append({
            **row, "river": "Indus", "data_type": "modelled_reanalysis", "operator": None,
            "location_note": ("GloFAS model grid cell - not a measuring gauge. Consolidated reanalysis to "
                              "31 May 2025, then operational GloFAS values (labelled modelled_operational)."),
            "catchment_area_km2": row["area_km2"], "variables": ["discharge"],
            "has_forecast_model": row["site_id"] in modelled,
        })
    for row in connection.execute(WAPDA_SQL).mappings():
        variables = [name for name, present in (("inflow", row["has_inflow"]), ("outflow", row["has_outflow"]),
                                                ("reservoir_level", row["has_level"])) if present]
        stations.append({
            **row, "data_type": "observed_gauge", "catchment_area_km2": row["area_km2"],
            "variables": variables, "has_forecast_model": row["site_id"] in modelled,
        })
    return stations


def site_kind(connection: Connection, site_id: str) -> str:
    """'glofas' or 'wapda'; raises NotFoundError for an unknown site."""
    if connection.execute(text("SELECT 1 FROM public.stations WHERE station_id = :s"), {"s": site_id}).first():
        return "glofas"
    if connection.execute(text("SELECT 1 FROM public.gauge_sites WHERE site_id = :s"), {"s": site_id}).first():
        return "wapda"
    known = [s["site_id"] for s in list_stations(connection)]
    raise NotFoundError(f"Unknown site '{site_id}'. Known sites: {', '.join(known)}")
