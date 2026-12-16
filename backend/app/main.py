"""Memoory API entry point."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, documents, health, products
from app.config import settings
from app.storage import ensure_bucket, get_s3

log = logging.getLogger("memoory")


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Run once when the API starts (before `yield`) and stops (after).

    On start we make sure the storage bucket exists. If storage is down we
    only log a warning, so the API still starts and /health/ready reports it.
    """
    try:
        ensure_bucket(get_s3())
    except Exception as exc:  # noqa: BLE001 - don't block startup; /health/ready reports it
        log.warning("Storage not ready at startup: %s", exc)
    yield


app = FastAPI(
    title="Memoory API",
    description="Your purchases, always remembered.",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,  # needed so the browser sends the session cookie
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(products.router)
app.include_router(documents.router)
app.include_router(documents.product_router)
