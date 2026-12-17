"""Personal access tokens for AI assistants (the MCP server).

A token looks like `mem_` + 43 random characters. The user sees it once, when
it's created; we keep only its SHA-256 hash and a short prefix to show in the list.
"""
import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ApiToken, User

TOKEN_PREFIX = "mem_"
MAX_TOKENS_PER_USER = 10
# Write last_used_at at most this often, not on every tool call.
LAST_USED_RESOLUTION = timedelta(minutes=5)


class TooManyTokens(Exception):
    """The user already has MAX_TOKENS_PER_USER tokens."""


def hash_token(token: str) -> str:
    """SHA-256 hex digest: what we store and look up instead of the token itself."""
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(db: Session, user: User, name: str) -> tuple[ApiToken, str]:
    """Create a token for the user.

    Args:
        db: Database session (committed here).
        user: Owner of the token.
        name: Label the user chose, e.g. "Claude Desktop".

    Returns:
        The stored row and the token itself. The token can't be shown again later.

    Raises:
        TooManyTokens: The user is at MAX_TOKENS_PER_USER.
    """
    count = db.scalar(select(func.count()).select_from(ApiToken).where(ApiToken.user_id == user.id))
    if count >= MAX_TOKENS_PER_USER:
        raise TooManyTokens
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)   # 256 random bits
    row = ApiToken(user_id=user.id, name=name.strip(), token_hash=hash_token(token),
                   prefix=token[:len(TOKEN_PREFIX) + 6])
    db.add(row)
    db.commit()
    return row, token


def user_for_token(db: Session, token: str) -> uuid.UUID | None:
    """The id of the user a token belongs to, or None if it's unknown or revoked.

    Also records when the token was last used (shown in the app), at most
    every few minutes so busy AI sessions don't write on every call.
    """
    if not token.startswith(TOKEN_PREFIX):
        return None
    row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(token)))
    if row is None:
        return None
    now = datetime.now(UTC)
    if row.last_used_at is None or now - row.last_used_at > LAST_USED_RESOLUTION:
        row.last_used_at = now
        db.commit()
    return row.user_id
