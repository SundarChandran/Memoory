"""Duplicate check before saving a product.

Rules (see docs/decisions.md):
- Only products with the SAME purchase date are compared. Without a
  purchase date we can't tell, so nothing is flagged.
- "Same item": brands don't conflict, and the model numbers match (if both
  have one) or the names are very similar.
- Same item + same invoice number -> **duplicate**: blocked.
- Same item, invoice number different or unknown -> **possible duplicate**:
  the user must confirm ("Save anyway") before it's saved.

One invoice can list several products (TV + soundbar), so a matching
invoice number alone is not a duplicate.
"""
import re
import uuid
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product

NAME_SIMILARITY = 0.8   # 0..1; 0.8 tolerates small OCR/typing differences


def normalize(value: str | None) -> str:
    """Lowercase and keep only letters and digits: "INV-1042 " -> "inv1042"."""
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def same_item(new: dict, existing: Product) -> bool:
    """Decide if a new product's fields describe the same item as an existing one.

    Args:
        new: Fields of the product about to be saved.
        existing: A saved product with the same purchase date.
    """
    new_brand, old_brand = normalize(new.get("brand")), normalize(existing.brand)
    if new_brand and old_brand and new_brand != old_brand:
        return False
    new_model, old_model = normalize(new.get("model")), normalize(existing.model)
    if new_model and old_model:
        return new_model == old_model
    a, b = normalize(new.get("name")), normalize(existing.name)
    if not a or not b:
        return False
    contained = min(len(a), len(b)) >= 4 and (a in b or b in a)
    return a == b or contained or SequenceMatcher(None, a, b).ratio() >= NAME_SIMILARITY


@dataclass
class DuplicateCheck:
    """Result of comparing a new product with the user's saved products."""
    duplicate: Product | None = None   # same item + same invoice: block
    similar: Product | None = None     # same item + same date: ask first


def find_duplicates(db: Session, user_id: uuid.UUID, new: dict) -> DuplicateCheck:
    """Look for a saved product that matches the new one.

    Args:
        db: Database session.
        user_id: Only this user's products are checked.
        new: Fields of the product about to be saved (purchase_date as a date).
    """
    purchase_date = new.get("purchase_date")
    if not isinstance(purchase_date, date):
        return DuplicateCheck()
    candidates = db.scalars(select(Product).where(
        Product.user_id == user_id, Product.purchase_date == purchase_date)).all()

    result = DuplicateCheck()
    new_invoice = normalize(new.get("invoice_number"))
    for product in candidates:
        if not same_item(new, product):
            continue
        if new_invoice and new_invoice == normalize(product.invoice_number):
            return DuplicateCheck(duplicate=product)
        result.similar = result.similar or product
    return result


def reject_duplicates(db: Session, user_id: uuid.UUID, new: dict, allow_similar: bool) -> None:
    """Stop the save with HTTP 409 if the product is (probably) already saved.

    The 409 detail is an object the frontend can act on:
    `{"code": "duplicate" | "possible_duplicate", "message": ..., "product_id": ...}`.

    Args:
        db: Database session.
        user_id: The logged-in user.
        new: Fields of the product about to be saved.
        allow_similar: True when the user pressed "Save anyway". Never skips
            the exact-duplicate block.

    Raises:
        HTTPException 409: Duplicate, or possible duplicate not yet confirmed.
    """
    check = find_duplicates(db, user_id, new)
    if check.duplicate:
        p = check.duplicate
        raise HTTPException(status.HTTP_409_CONFLICT, {
            "code": "duplicate",
            "message": f'Duplicate entry: "{p.name}" from invoice {p.invoice_number} '
                       f"is already saved.",
            "product_id": str(p.id),
        })
    if check.similar and not allow_similar:
        p = check.similar
        raise HTTPException(status.HTTP_409_CONFLICT, {
            "code": "possible_duplicate",
            "message": f'"{p.name}" bought on {p.purchase_date:%d %b %Y} is already saved. '
                       f"If this is a different item, choose Save anyway.",
            "product_id": str(p.id),
        })
