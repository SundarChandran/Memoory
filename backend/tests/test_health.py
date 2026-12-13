from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_liveness():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_ready_reports_storage_failure_as_503(needs_db):
    with patch("app.api.health.get_minio", side_effect=ConnectionError("down")):
        r = client.get("/health/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["storage"].startswith("error")


def test_ready_ok_when_all_dependencies_up(needs_db):
    with patch("app.api.health.get_minio") as m:
        m.return_value.bucket_exists.return_value = True
        r = client.get("/health/ready")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
