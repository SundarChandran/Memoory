"""Notifications API: the bell. Alerts are created by the worker (app/worker.py)."""
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user
from app.db import get_db
from app.models import Notification, User
from app.schemas import NotificationOut

router = APIRouter(prefix="/notifications", tags=["notifications"])
MAX_LISTED = 50


def _get_owned(db: Session, user: User, notification_id: uuid.UUID) -> Notification:
    """Load one of the user's notifications, or 404."""
    notification = db.scalar(select(Notification).where(
        Notification.id == notification_id, Notification.user_id == user.id))
    if notification is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    return notification


@router.get("", response_model=list[NotificationOut])
def list_notifications(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The user's notifications that aren't dismissed: unread first, then newest."""
    rows = db.scalars(
        select(Notification)
        .where(Notification.user_id == user.id, Notification.dismissed_at.is_(None))
        .options(selectinload(Notification.product))
        .order_by(Notification.is_read, Notification.created_at.desc(), Notification.due_date)
        .limit(MAX_LISTED)).all()
    return [NotificationOut(id=n.id, rule=n.rule, message=n.message, due_date=n.due_date,
                            is_read=n.is_read, created_at=n.created_at, product_id=n.product_id,
                            product_name=n.product.name, cover_id=n.cover_id) for n in rows]


@router.post("/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def mark_read(notification_id: uuid.UUID, db: Session = Depends(get_db),
              user: User = Depends(current_user)):
    """Mark one notification as read."""
    _get_owned(db, user, notification_id).is_read = True
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/read-all", status_code=status.HTTP_204_NO_CONTENT)
def mark_all_read(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Mark all of the user's notifications as read (one UPDATE)."""
    db.execute(update(Notification).where(Notification.user_id == user.id,
                                          Notification.is_read.is_(False)).values(is_read=True))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{notification_id}/dismiss", status_code=status.HTTP_204_NO_CONTENT)
def dismiss(notification_id: uuid.UUID, db: Session = Depends(get_db),
            user: User = Depends(current_user)):
    """Hide a notification for good. The row stays, so the worker won't recreate it."""
    notification = _get_owned(db, user, notification_id)
    notification.dismissed_at = datetime.now(UTC)
    notification.is_read = True
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
