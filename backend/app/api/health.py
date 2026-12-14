"""Health checks: is the API up, and can it reach Postgres and file storage?"""
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.storage import bucket_exists, get_s3

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    """Liveness check: the API process is running.

    Kubernetes restarts the pod if this fails. It checks nothing external.
    """
    return {"status": "ok"}


@router.get("/health/ready")
def ready(response: Response, db: Session = Depends(get_db)) -> dict:
    """Readiness check: Postgres (with pgvector) and file storage are reachable.

    Kubernetes sends traffic only when this returns 200.

    Returns:
        `{"status": "ok" | "degraded", "checks": {...}}`, with HTTP 503 when
        any check fails.
    """
    checks: dict[str, str] = {}

    try:
        db.execute(text("SELECT 1"))
        has_vector = db.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar()
        checks["database"] = "ok" if has_vector else "pgvector extension missing"
    except Exception as exc:  # noqa: BLE001 - report any DB failure
        checks["database"] = f"error: {type(exc).__name__}"

    try:
        found = bucket_exists(get_s3(), settings.s3_bucket)
        checks["storage"] = "ok" if found else "bucket missing"
    except Exception as exc:  # noqa: BLE001
        checks["storage"] = f"error: {type(exc).__name__}"

    healthy = all(v == "ok" for v in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if healthy else "degraded", "checks": checks}
