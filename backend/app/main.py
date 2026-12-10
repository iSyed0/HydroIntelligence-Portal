"""
HydroAI API - entry point
=========================

Run (from the HydroAI folder, virtual environment active):
    python -m uvicorn app.main:app --app-dir backend --reload --port 8000

Then open:
    http://localhost:8000/docs     interactive documentation (try every endpoint)
    http://localhost:8000/health   quick check that the API and database are up

What this file sets up
----------------------
- Logging: one line per request (method, path, status, time taken) plus errors.
- CORS: lets the React dashboard (another port) call the API from the browser.
  Allowed addresses come from CORS_ORIGINS in .env.
- Error handling: service errors become clear JSON errors with the right HTTP code:
    400 bad request (e.g. start after end)     404 not found (unknown site, no data)
    422 invalid input (checked automatically)  503 database or model file unavailable
    500 unexpected - logged in full, the client gets a short message only.
"""

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from app.api.v1 import router
from app.config import get_settings
from app.schemas import Health
from app.services import BadRequestError, NotFoundError, ServiceUnavailableError
from app.database.session import get_engine
from app.services.health import check_health
from app.services.predictions import preload_production_models

VERSION = "0.1.0"
settings = get_settings()
logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
logger = logging.getLogger("hydroai.api")

@asynccontextmanager
async def lifespan(_: FastAPI):
    """At startup, log any problem once so it is visible in the terminal straight away."""
    result = check_health()
    for problem in result["problems"]:
        logger.warning("Startup check: %s", problem)
    if not result["problems"]:
        logger.info("Startup check: database, models and data OK")
    if result["database"]:
        try:   # warm the model cache so the first forecast request is fast
            with get_engine().connect() as connection:
                logger.info("Models loaded at startup: %s", ", ".join(preload_production_models(connection)) or "none")
        except Exception as error:   # never block startup
            logger.warning("Could not preload models: %s", error)
    yield


app = FastAPI(
    lifespan=lifespan,
    title="HydroAI API",
    version=VERSION,
    description=(
        "Hydrological data and next-day flow predictions for the Indus River Basin.\n\n"
        "**Data types are always labelled**: `modelled_reanalysis` (GloFAS, ERA5, NASA POWER) is model output; "
        "`observed_gauge` (WAPDA) is measured.\n\n"
        "**Research prototype - not a validated flood-warning system.**"
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    took_ms = (time.perf_counter() - started) * 1000
    logger.info("%s %s -> %s (%.0f ms)", request.method, request.url.path, response.status_code, took_ms)
    return response


@app.exception_handler(NotFoundError)
async def not_found(_: Request, error: NotFoundError):
    return JSONResponse(status_code=404, content={"detail": str(error)})


@app.exception_handler(BadRequestError)
async def bad_request(_: Request, error: BadRequestError):
    return JSONResponse(status_code=400, content={"detail": str(error)})


@app.exception_handler(ServiceUnavailableError)
async def unavailable(_: Request, error: ServiceUnavailableError):
    logger.error("Service unavailable: %s", error)
    return JSONResponse(status_code=503, content={"detail": str(error)})


@app.exception_handler(OperationalError)
async def database_down(_: Request, error: OperationalError):
    logger.error("Database error: %s", error.orig)
    return JSONResponse(status_code=503, content={"detail": "Database unavailable. Is PostgreSQL running?"})


@app.exception_handler(Exception)
async def unexpected(request: Request, error: Exception):
    logger.exception("Unexpected error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error - see the API log."})


@app.get("/health", response_model=Health, tags=["Health"],
         summary="Is the API working? Database, model files and data freshness, with plain-language problems")
def health():
    return {**check_health(), "version": VERSION}



app.include_router(router)
