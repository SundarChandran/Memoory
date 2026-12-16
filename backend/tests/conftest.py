import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import auth
from app.db import SessionLocal, engine
from app.main import app
from app.models import User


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


@pytest.fixture
def make_user(needs_db):
    """Create a user and return a TestClient logged in as them."""
    created = []

    def _make() -> TestClient:
        with SessionLocal() as db:
            sub = f"test-{uuid.uuid4()}"
            user = User(google_sub=sub, email=f"{sub}@example.com")
            db.add(user)
            db.commit()
            created.append(user.id)
            client = TestClient(app)
            client.cookies.set(auth.COOKIE_NAME, auth.create_session_token(user.id))
            return client

    yield _make
    with SessionLocal() as db:
        for user_id in created:
            db.delete(db.get(User, user_id))
        db.commit()
