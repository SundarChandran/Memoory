"""Health checks: is the API up, and can it reach Postgres and MinIO?"""
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.storage import get_minio

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    """Liveness: the process is running."""
    return {"status": "ok"}


@router.get("/health/ready")
def ready(response: Response, db: Session = Depends(get_db)) -> dict:
    """Readiness: dependencies are reachable. Returns 503 if any check fails."""
    checks: dict[str, str] = {}

    try:
        db.execute(text("SELECT 1"))
        has_vector = db.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar()
        checks["database"] = "ok" if has_vector else "pgvector extension missing"
    except Exception as exc:  # noqa: BLE001 - report any DB failure
        checks["database"] = f"error: {type(exc).__name__}"

    try:
        found = get_minio().bucket_exists(settings.minio_bucket)
        checks["storage"] = "ok" if found else "bucket missing"
    except Exception as exc:  # noqa: BLE001
        checks["storage"] = f"error: {type(exc).__name__}"

    healthy = all(v == "ok" for v in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if healthy else "degraded", "checks": checks}
