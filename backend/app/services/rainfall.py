"""
Daily rainfall (and ERA5 snowfall) for one weather point, or averaged over all the
weather points inside a site's catchment. Both sources are MODELLED reanalysis.
"""

from datetime import date

from sqlalchemy import Connection, text

from app.services import BadRequestError, NotFoundError
from app.services.observations import check_dates

TABLES = {
    "era5": ("silver.weather_era5_daily", "AVG(snowfall_cm)"),
    "nasa": ("silver.weather_nasa_daily", "NULL"),        # NASA POWER has no snowfall variable
}


def points_for(connection: Connection, point_id: str | None, site_id: str | None) -> tuple[str, list[str]]:
    if bool(point_id) == bool(site_id):
        raise BadRequestError("Give exactly one of point_id (one weather point) or site_id (catchment average).")
    if point_id:
        exists = connection.execute(text("SELECT 1 FROM public.weather_points WHERE point_id = :p"),
                                    {"p": point_id}).first()
        if not exists:
            known = connection.execute(text("SELECT point_id FROM public.weather_points ORDER BY 1")).scalars().all()
            raise NotFoundError(f"Unknown weather point '{point_id}'. Known points: {', '.join(known)}")
        return point_id, [point_id]
    points = connection.execute(text("""
        SELECT p.point_id FROM public.catchments c
        JOIN public.weather_points p ON ST_Contains(c.geom, p.geom)
        WHERE c.site_id = :s ORDER BY p.point_id"""), {"s": site_id}).scalars().all()
    if not points:
        raise NotFoundError(f"No catchment with weather points for site '{site_id}'.")
    return f"{site_id}_catchment", list(points)


def get_rainfall(connection: Connection, point_id: str | None, site_id: str | None, weather_source: str,
                 start: date | None, end: date | None) -> dict:
    check_dates(start, end)
    location, points = points_for(connection, point_id, site_id)
    table, snowfall_sql = TABLES[weather_source]
    rows = connection.execute(text(f"""
        SELECT obs_date, AVG(precipitation_mm) AS precipitation_mm, {snowfall_sql} AS snowfall_cm,
               MIN(source) AS source, MIN(data_type) AS data_type, MIN(time_standard) AS time_standard
        FROM {table}
        WHERE location_id = ANY(:points)
          AND obs_date >= COALESCE(CAST(:start AS date), '-infinity') AND obs_date <= COALESCE(CAST(:end AS date), 'infinity')
        GROUP BY obs_date ORDER BY obs_date"""),
        {"points": points, "start": start, "end": end}).mappings().all()
    if not rows:
        raise NotFoundError(f"No {weather_source} rainfall for {location} in that period.")
    values = [{"date": r["obs_date"],
               "precipitation_mm": None if r["precipitation_mm"] is None else round(r["precipitation_mm"], 2),
               "snowfall_cm": None if r["snowfall_cm"] is None else round(r["snowfall_cm"], 2)} for r in rows]
    return {"location": location, "points_used": points, "weather_source": weather_source,
            "source": rows[0]["source"], "data_type": rows[0]["data_type"], "time_standard": rows[0]["time_standard"],
            "count": len(values), "total_mm": round(sum(v["precipitation_mm"] or 0 for v in values), 1),
            "values": values}
