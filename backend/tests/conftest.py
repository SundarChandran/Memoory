import pytest
from sqlalchemy import text

from app.db import engine


@pytest.fixture(scope="session")
def db_available() -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def needs_db(db_available):
    if not db_available:
        pytest.skip("Postgres not reachable (run docker compose up db)")
