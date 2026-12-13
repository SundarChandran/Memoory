from unittest.mock import patch

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws

from app.config import settings
from app.main import app

client = TestClient(app)


def test_liveness():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_ready_reports_storage_failure_as_503(needs_db):
    with patch("app.api.health.get_s3", side_effect=ConnectionError("down")):
        r = client.get("/health/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["storage"].startswith("error")


@mock_aws
def test_ready_reports_missing_bucket(needs_db):
    s3 = boto3.client("s3", region_name="us-east-1")
    with patch("app.api.health.get_s3", return_value=s3):
        r = client.get("/health/ready")
    assert r.status_code == 503
    assert r.json()["checks"]["storage"] == "bucket missing"


@mock_aws
def test_ready_ok_when_all_dependencies_up(needs_db):
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=settings.s3_bucket)
    with patch("app.api.health.get_s3", return_value=s3):
        r = client.get("/health/ready")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
