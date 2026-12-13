"""S3-compatible storage for original bill and warranty files.

Uses boto3, so the same code works with SeaweedFS (local), Oracle Object
Storage, AWS S3, or any other S3-compatible provider. Only config changes.
"""
import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import ClientError

from app.config import settings


def get_s3() -> BaseClient:
    """Create a boto3 S3 client for our configured storage.

    Path-style addressing (`host/bucket/key`) is needed for SeaweedFS and
    most self-hosted S3 servers. Short timeouts so health checks fail fast.
    """
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
        config=Config(
            s3={"addressing_style": "path"},  # bucket in the path, not the hostname
            connect_timeout=3,
            read_timeout=10,
            retries={"max_attempts": 2},
        ),
    )


def bucket_exists(client: BaseClient, bucket: str) -> bool:
    """Return True if the bucket exists, False if it doesn't.

    Raises:
        ClientError: For any other S3 error (e.g. wrong credentials), so the
            caller sees the real problem instead of "missing".
    """
    try:
        client.head_bucket(Bucket=bucket)
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchBucket"):
            return False
        raise


def ensure_bucket(client: BaseClient) -> None:
    """Create the documents bucket if it doesn't exist yet.

    Called on startup, so a fresh local setup needs no manual steps.
    """
    if not bucket_exists(client, settings.s3_bucket):
        client.create_bucket(Bucket=settings.s3_bucket)
