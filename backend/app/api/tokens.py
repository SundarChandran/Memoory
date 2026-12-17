"""Personal access tokens: list, create, revoke (for connecting AI assistants over MCP)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import ApiToken, User
from app.schemas import TokenCreated, TokenIn, TokenOut
from app.tokens import MAX_TOKENS_PER_USER, TooManyTokens, create_token

router = APIRouter(prefix="/tokens", tags=["tokens"])


@router.get("", response_model=list[TokenOut])
def list_tokens(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The user's tokens, newest first. Never includes the tokens themselves."""
    return db.scalars(select(ApiToken).where(ApiToken.user_id == user.id)
                      .order_by(ApiToken.created_at.desc())).all()


@router.post("", response_model=TokenCreated, status_code=status.HTTP_201_CREATED)
def new_token(body: TokenIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Create a token. The response is the only time the token is shown.

    Raises:
        HTTPException 409: The user already has the maximum number of tokens.
    """
    try:
        row, token = create_token(db, user, body.name)
    except TooManyTokens:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"You can have up to {MAX_TOKENS_PER_USER} tokens. Revoke one first.") from None
    return TokenCreated(**TokenOut.model_validate(row).model_dump(), token=token)


@router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(token_id: uuid.UUID, db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    """Revoke a token: any AI assistant using it loses access immediately.

    Raises:
        HTTPException 404: No such token for this user.
    """
    row = db.get(ApiToken, token_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Token not found")
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
