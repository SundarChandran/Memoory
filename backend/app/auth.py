"""Login: verify the Google ID token, then issue our own session JWT in a cookie.

Flow:
  1. React gets an ID token from Google ("Sign in with Google" button).
  2. POST /auth/google sends it here; we verify signature, audience and expiry.
  3. We upsert the user and set an httpOnly session cookie (our JWT).
  4. Every protected route uses `current_user`, which reads that cookie.
"""
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, Request, status
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import User

COOKIE_NAME = "memoory_session"
ALGORITHM = "HS256"


def verify_google_token(token: str) -> dict:
    """Return Google's claims (sub, email, name, picture) or raise ValueError."""
    if not settings.google_client_id:
        raise ValueError("GOOGLE_CLIENT_ID is not configured")
    claims = id_token.verify_oauth2_token(
        token, google_requests.Request(), settings.google_client_id)
    if not claims.get("email_verified"):
        raise ValueError("Google email is not verified")
    return claims


def create_session_token(user_id: uuid.UUID) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.session_ttl_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise unauthorized
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
        user_id = uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise unauthorized from None
    user = db.get(User, user_id)
    if user is None:
        raise unauthorized
    return user
