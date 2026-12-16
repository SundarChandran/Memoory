import hashlib
import math
import os
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import auth, embeddings
from app.db import SessionLocal, engine
from app.main import app
from app.models import EMBEDDING_DIM, User


@pytest.fixture(autouse=True)
def no_ollama(monkeypatch):
    """Tests never reach a real Ollama, even if your .env sets OLLAMA_URL.

    Fallback tests set the URL themselves and mock the HTTP call.
    """
    from app.config import settings
    monkeypatch.setattr(settings, "ollama_url", "")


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
    """Skip database tests when Postgres isn't running (local convenience).

    In CI, REQUIRE_DB=1 turns that skip into a failure, so a broken database
    setup can't make the build green by quietly skipping half the tests.
    """
    if not db_available:
        if os.environ.get("REQUIRE_DB") == "1":
            pytest.fail("Postgres not reachable and REQUIRE_DB=1")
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


class FakeEmbedder:
    """Stand-in for bge-small: a normalized bag-of-words vector.

    Texts sharing words get similar vectors, which is enough to test the
    search SQL and ranking without downloading the real model.
    """

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * EMBEDDING_DIM
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % EMBEDDING_DIM] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


@pytest.fixture(autouse=True)
def fake_embedder(monkeypatch):
    """Never load the real model in tests (it's a 67 MB download)."""
    fake = FakeEmbedder()
    monkeypatch.setattr(embeddings, "_embedder", fake)
    return fake
