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
from google.auth import exceptions as google_exceptions
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import User

COOKIE_NAME = "memoory_session"
ALGORITHM = "HS256"


def verify_google_token(token: str) -> dict:
    """Check a Google ID token and return its claims.

    Verifies Google's signature (using Google's public keys), that the
    audience is our GOOGLE_CLIENT_ID, that it hasn't expired, and that the
    email is verified.

    Args:
        token: The ID token from the "Sign in with Google" button.

    Returns:
        Claims dict with `sub` (stable Google id), `email`, `name`, `picture`.

    Raises:
        ValueError: The token is invalid, or GOOGLE_CLIENT_ID isn't set.
    """
    if not settings.google_client_id:
        raise ValueError("GOOGLE_CLIENT_ID is not configured")
    try:
        claims = id_token.verify_oauth2_token(
            token, google_requests.Request(), settings.google_client_id)
    except google_exceptions.GoogleAuthError as exc:  # e.g. wrong issuer
        raise ValueError(str(exc)) from exc
    if not claims.get("email_verified"):
        raise ValueError("Google email is not verified")
    return claims


def create_session_token(user_id: uuid.UUID) -> str:
    """Create our signed session JWT for a user.

    Args:
        user_id: Our user id, stored as the `sub` claim.

    Returns:
        The encoded JWT. It expires after SESSION_TTL_MINUTES.
    """
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.session_ttl_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """FastAPI dependency: the user who sent this request.

    Reads the session cookie, checks the JWT signature and expiry, and
    loads the user. Add `user: User = Depends(current_user)` to any route
    that needs login.

    Raises:
        HTTPException 401: No cookie, a bad or expired token, or the user
            no longer exists.
    """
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
