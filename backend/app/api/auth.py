"""Auth endpoints: login with Google, logout, who am I."""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth
from app.config import settings
from app.db import get_db
from app.models import User
from app.schemas import GoogleLogin, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/google", response_model=UserOut)
def login_with_google(body: GoogleLogin, response: Response, db: Session = Depends(get_db)):
    try:
        claims = auth.verify_google_token(body.credential)
    except ValueError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"Invalid Google token: {exc}") from None

    # Upsert by Google's stable account id (sub), not by email.
    user = db.scalar(select(User).where(User.google_sub == claims["sub"]))
    if user is None:
        user = User(google_sub=claims["sub"], email=claims["email"])
        db.add(user)
    user.email = claims["email"]
    user.name = claims.get("name")
    user.avatar_url = claims.get("picture")
    db.commit()
    db.refresh(user)

    response.set_cookie(
        auth.COOKIE_NAME,
        auth.create_session_token(user.id),
        max_age=settings.session_ttl_minutes * 60,
        httponly=True,             # JavaScript can't read it (XSS-safe)
        secure=settings.cookie_secure,
        samesite="lax",            # not sent on cross-site POSTs (CSRF protection)
    )
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response):
    response.delete_cookie(auth.COOKIE_NAME)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(auth.current_user)):
    return user
