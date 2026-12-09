"""
Test setup.

- Makes the backend importable as `app`.
- test_api.py and test_integration.py need the real `hydro` database with data. When it cannot
  be reached (e.g. on GitHub Actions) those tests are SKIPPED with a clear reason, while the
  database-free unit tests (test_unit.py) still run.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

DATABASE_TESTS = {"test_api.py", "test_integration.py"}


def database_available() -> bool:
    try:
        from sqlalchemy import text

        from app.database.session import get_engine
        with get_engine().connect() as connection:
            return connection.execute(text("SELECT to_regclass('gold.features_next_day_kalabagh')")).scalar() is not None
    except Exception:
        return False


def pytest_collection_modifyitems(config, items):
    if database_available():
        return
    skip = pytest.mark.skip(reason="HydroAI database with built data not reachable - database tests skipped")
    for item in items:
        if Path(str(item.fspath)).name in DATABASE_TESTS:
            item.add_marker(skip)
