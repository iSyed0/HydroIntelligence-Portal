"""
Database models.

The tables are created and filled by the pipeline scripts (data-engineering/ and
ai-ml/), not by the API, so the API does not define ORM table classes. It reads the
tables with plain SQL in app/services/. The tables it reads:

public  stations, gauge_sites, weather_points, catchments, flood_events, flood_extents,
        plus the raw (Bronze) tables used for pipeline status
silver  discharge_daily, observed_daily_wapda, weather_era5_daily, weather_nasa_daily
gold    features_next_day_<site>, feature_catalogue
ml      model_runs, predictions
"""
