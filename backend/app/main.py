"""Memoory API entry point."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health
from app.storage import ensure_bucket, get_minio

log = logging.getLogger("memoory")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        ensure_bucket(get_minio())
    except Exception as exc:  # noqa: BLE001 - don't block startup; /health/ready reports it
        log.warning("MinIO not ready at startup: %s", exc)
    yield


app = FastAPI(
    title="Memoory API",
    description="Your purchases, always remembered.",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(health.router)
