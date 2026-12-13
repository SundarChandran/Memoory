"""Storage helpers against a mocked S3 API (moto)."""
import boto3
import pytest
from moto import mock_aws

from app.config import settings
from app.storage import bucket_exists, ensure_bucket


@pytest.fixture
def s3():
    with mock_aws():
        yield boto3.client("s3", region_name="us-east-1")


def test_ensure_bucket_creates_once(s3):
    assert bucket_exists(s3, settings.s3_bucket) is False
    ensure_bucket(s3)
    ensure_bucket(s3)  # second call is a no-op, not an error
    assert bucket_exists(s3, settings.s3_bucket) is True


def test_upload_and_download_roundtrip(s3):
    ensure_bucket(s3)
    s3.put_object(Bucket=settings.s3_bucket, Key="u1/bill.pdf", Body=b"%PDF-1.4 test")
    got = s3.get_object(Bucket=settings.s3_bucket, Key="u1/bill.pdf")["Body"].read()
    assert got == b"%PDF-1.4 test"
