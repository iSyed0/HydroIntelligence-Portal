"""
Database connection for the API.

One SQLAlchemy engine (a pool of connections) is shared by all requests.
get_connection() is a FastAPI "dependency": each request borrows a connection
and returns it to the pool when the request finishes, even if it fails.
The API only READS from the database - the pipeline scripts are the only writers.
"""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.engine import URL

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    s = get_settings()
    url = URL.create("postgresql+psycopg", username=s.postgres_user, password=s.postgres_password,
                     host=s.postgres_host, port=s.postgres_port, database=s.postgres_db)
    # pool_pre_ping: test a pooled connection before use, so a restarted database does not break requests.
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def get_connection() -> Iterator[Connection]:
    with get_engine().connect() as connection:
        yield connection
