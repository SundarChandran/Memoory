"""API tests for login and the Products API (needs Postgres)."""
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.db import SessionLocal
from app.main import app
from app.models import User


def fake_claims(sub: str) -> dict:
    return {"sub": sub, "email": f"{sub}@example.com", "name": "Test User",
            "picture": None, "email_verified": True}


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


# ---------- auth ----------

def test_login_creates_user_and_sets_cookie(needs_db):
    sub = f"login-{uuid.uuid4()}"
    client = TestClient(app)
    with patch("app.auth.verify_google_token", return_value=fake_claims(sub)):
        r = client.post("/auth/google", json={"credential": "fake"})
    assert r.status_code == 200
    assert r.json()["email"] == f"{sub}@example.com"
    assert "httponly" in r.headers["set-cookie"].lower()

    me = client.get("/auth/me")
    assert me.status_code == 200 and me.json()["email"] == f"{sub}@example.com"

    with SessionLocal() as db:
        db.delete(db.get(User, uuid.UUID(me.json()["id"])))
        db.commit()


def test_login_rejects_bad_token(needs_db):
    with patch("app.auth.verify_google_token", side_effect=ValueError("bad")):
        r = TestClient(app).post("/auth/google", json={"credential": "x"})
    assert r.status_code == 401


def test_protected_routes_need_login():
    client = TestClient(app)
    assert client.get("/auth/me").status_code == 401
    assert client.get("/products").status_code == 401
    client.cookies.set(auth.COOKIE_NAME, "not-a-jwt")
    assert client.get("/products").status_code == 401


# ---------- products ----------

def test_create_computes_dates_status_and_missing(make_user):
    client = make_user()
    r = client.post("/products", json={
        "name": "Washing machine", "purchase_date": "2018-01-10",
        "warranty_years": 2, "lifespan_years": 5,
    })
    assert r.status_code == 201
    p = r.json()
    assert p["warranty_end_date"] == "2020-01-10"
    assert p["status"] == "warranty_expired"
    assert p["lifespan_exceeded"] is True
    assert p["lifespan_source"] == "user"
    assert p["missing_fields"] == ["store", "cost"]


def test_list_by_status_and_replace(make_user):
    client = make_user()
    pid = client.post("/products", json={"name": "TV", "purchase_date": "2026-06-01",
                                         "warranty_years": 1}).json()["id"]
    assert [p["id"] for p in client.get("/products?status=active").json()] == [pid]

    r = client.post(f"/products/{pid}/replace")
    assert r.json()["status"] == "replaced" and r.json()["replaced_at"]
    assert client.get("/products?status=active").json() == []
    assert [p["id"] for p in client.get("/products?status=replaced").json()] == [pid]


def test_patch_updates_only_sent_fields(make_user):
    client = make_user()
    pid = client.post("/products", json={"name": "AC", "store": "Croma"}).json()["id"]
    r = client.patch(f"/products/{pid}", json={"cost": "42999.00"})
    assert r.status_code == 200
    assert r.json()["store"] == "Croma"
    assert r.json()["cost"] == "42999.00"
    assert "cost" not in r.json()["missing_fields"]


def test_users_cannot_see_each_others_products(make_user):
    alice, bob = make_user(), make_user()
    pid = alice.post("/products", json={"name": "Alice's fridge"}).json()["id"]

    assert bob.get("/products").json() == []
    assert bob.get(f"/products/{pid}").status_code == 404
    assert bob.patch(f"/products/{pid}", json={"name": "mine"}).status_code == 404
    assert bob.post(f"/products/{pid}/replace").status_code == 404


def test_google_library_errors_become_value_error():
    from google.auth import exceptions as google_exceptions

    from app.config import settings
    with patch.object(settings, "google_client_id", "test-client"), \
         patch("app.auth.id_token.verify_oauth2_token",
               side_effect=google_exceptions.GoogleAuthError("wrong issuer")):
        with pytest.raises(ValueError):
            auth.verify_google_token("x")
