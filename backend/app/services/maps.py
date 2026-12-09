"""
Map layers as GeoJSON (the format web maps such as Leaflet read directly).

Geometries are simplified in PostGIS before sending: the 2022 flood extent alone has
about 348,000 points (5.6 MB), far too heavy for a browser. `simplify` is the tolerance in
degrees (0.005 deg is roughly 500 m) - fine for display, NOT for area calculations
(areas in the properties come from the full-detail geometry).
ST_Simplify is used rather than ST_SimplifyPreserveTopology: on the flood extent it takes
0.2 s instead of 19 s. It can leave tiny self-crossings, which web maps draw without problems.
"""

import json

from sqlalchemy import Connection, text

EXTENTS_SQL = text("""
SELECT extent_id, event_code, period_start, period_end, water_class, sensor, validation_status,
       area_km2_published, area_km2_computed, data_type, source, licence,
       ST_AsGeoJSON(ST_Simplify(geom, :tolerance, true), 5) AS geometry
FROM public.flood_extents ORDER BY period_start
""")

EVENTS_SQL = text("""
SELECT event_id, name, start_date, end_date, alert_level, severity_text, glide, report_url, data_type, source,
       ST_AsGeoJSON(geom, 5) AS geometry
FROM public.flood_events ORDER BY start_date
""")

CATCHMENTS_SQL = text("""
SELECT catchment_id, site_id, description, subbasin_count, area_km2, source,
       ST_AsGeoJSON(ST_Simplify(geom, :tolerance, true), 5) AS geometry
FROM public.catchments ORDER BY area_km2 DESC
""")

RIVERS_SQL = text("""
SELECT hyriv_id, upland_skm, length_km, ord_stra, dis_av_cms, source,
       ST_AsGeoJSON(ST_Simplify(geom, :tolerance, true), 5) AS geometry
FROM public.rivers WHERE upland_skm >= :min_upland ORDER BY upland_skm DESC
""")


def to_features(rows, layer: str) -> list[dict]:
    features = []
    for row in rows:
        properties = {k: (v.isoformat() if hasattr(v, "isoformat") else v)
                      for k, v in row.items() if k != "geometry"}
        properties["layer"] = layer
        features.append({"type": "Feature", "geometry": json.loads(row["geometry"]) if row["geometry"] else None,
                         "properties": properties})
    return features


def get_flood_maps(connection: Connection, include_events: bool, tolerance: float) -> dict:
    features = to_features(connection.execute(EXTENTS_SQL, {"tolerance": tolerance}).mappings(), "flood_extent")
    notes = ["flood_extent: satellite-derived (NOAA VIIRS), Jul-Aug 2022, NOT field validated; licence CC BY-SA.",
             f"Geometries simplified with tolerance {tolerance} degrees for display."]
    if include_events:
        features += to_features(connection.execute(EVENTS_SQL).mappings(), "flood_event")
        notes.append("flood_event: GDACS recorded flood events (one representative point per event).")
    return {"type": "FeatureCollection", "features": features, "notes": notes}


def get_catchments(connection: Connection, tolerance: float) -> dict:
    features = to_features(connection.execute(CATCHMENTS_SQL, {"tolerance": tolerance}).mappings(), "catchment")
    return {"type": "FeatureCollection", "features": features,
            "notes": ["HydroSHEDS HydroBASINS level 8; each catchment = all sub-basins draining to the site.",
                      f"Geometries simplified with tolerance {tolerance} degrees for display."]}


def get_rivers(connection: Connection, min_upland_km2: float, tolerance: float) -> dict:
    features = to_features(connection.execute(RIVERS_SQL, {"tolerance": tolerance,
                                                            "min_upland": min_upland_km2}).mappings(), "river")
    return {"type": "FeatureCollection", "features": features,
            "notes": [f"HydroSHEDS HydroRIVERS, Indus system, upstream area >= {min_upland_km2:,.0f} km2."]}
