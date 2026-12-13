"""Products API. Every query is scoped to the logged-in user."""
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.db import get_db
from app.models import Product, ProductStatus, User
from app.products import apply_fields, refresh_derived
from app.schemas import ProductCreate, ProductOut, ProductUpdate

router = APIRouter(prefix="/products", tags=["products"])


def _get_owned(db: Session, user: User, product_id: uuid.UUID) -> Product:
    product = db.scalar(
        select(Product).where(Product.id == product_id, Product.user_id == user.id))
    if product is None:
        # 404 (not 403) so we don't reveal that another user's product exists.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return product


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(body: ProductCreate, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    product = Product(user_id=user.id)
    apply_fields(product, body.model_dump(exclude_none=True))
    refresh_derived(product)
    db.add(product)
    db.commit()
    db.refresh(product)
    return product


@router.get("", response_model=list[ProductOut])
def list_products(
    product_status: ProductStatus | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """?status=active (Active page), warranty_expired (Archive), replaced (Replaced)."""
    query = select(Product).where(Product.user_id == user.id)
    if product_status is not None:
        query = query.where(Product.status == product_status)
    return db.scalars(query.order_by(Product.created_at.desc())).all()


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: uuid.UUID, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    return _get_owned(db, user, product_id)


@router.patch("/{product_id}", response_model=ProductOut)
def update_product(product_id: uuid.UUID, body: ProductUpdate,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    product = _get_owned(db, user, product_id)
    fields = body.model_dump(exclude_unset=True)
    if fields.get("name") is None:
        fields.pop("name", None)  # name can't be cleared
    apply_fields(product, fields)
    refresh_derived(product)
    db.commit()
    db.refresh(product)
    return product


@router.post("/{product_id}/replace", response_model=ProductOut)
def mark_replaced(product_id: uuid.UUID, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    product = _get_owned(db, user, product_id)
    if product.status != ProductStatus.replaced:
        product.status = ProductStatus.replaced
        product.replaced_at = datetime.now(UTC)
        db.commit()
        db.refresh(product)
    return product
