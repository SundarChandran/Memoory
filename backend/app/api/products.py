"""Products API. Every query is scoped to the logged-in user."""
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth import current_user
from app.db import get_db
from app.duplicates import reject_duplicates
from app.models import Cover, Product, ProductStatus, User
from app.products import apply_fields, refresh_derived
from app.rag import index_documents_safely
from app.schemas import CoverIn, ProductCreate, ProductOut, ProductUpdate

router = APIRouter(prefix="/products", tags=["products"])


def _get_owned(db: Session, user: User, product_id: uuid.UUID) -> Product:
    """Load a product only if it belongs to the given user.

    Raises:
        HTTPException 404: The product doesn't exist or belongs to someone
            else. We use 404, not 403, so we don't reveal it exists.
    """
    product = db.scalar(
        select(Product).where(Product.id == product_id, Product.user_id == user.id))
    if product is None:
        # 404 (not 403) so we don't reveal that another user's product exists.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return product


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(body: ProductCreate,
                   allow_duplicate: bool = Query(False, description="User chose 'Save anyway'"),
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Create a product for the logged-in user.

    End dates, status, `lifespan_exceeded` and `missing_fields` are
    computed from the fields sent; the client can't set them directly.

    Returns:
        The new product, with HTTP 201.

    Raises:
        HTTPException 409: Duplicate or possible duplicate (see app/duplicates.py).
    """
    fields = body.model_dump(exclude_none=True)
    reject_duplicates(db, user.id, fields, allow_similar=allow_duplicate)
    product = Product(user_id=user.id)
    apply_fields(product, fields)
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
    """List the user's products, newest first.

    Args:
        product_status: Optional filter, sent as `?status=`.
            `active` = Active page, `warranty_expired` = Archive page,
            `replaced` = Replaced page. Omit it to get everything.
    """
    # selectinload: fetch all products' documents in one extra query, not one per product.
    query = select(Product).where(Product.user_id == user.id).options(
        selectinload(Product.documents), selectinload(Product.covers))
    if product_status is not None:
        query = query.where(Product.status == product_status)
    return db.scalars(query.order_by(Product.created_at.desc())).all()


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: uuid.UUID, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    """Return one of the user's products, or 404."""
    return _get_owned(db, user, product_id)


@router.patch("/{product_id}", response_model=ProductOut)
def update_product(product_id: uuid.UUID, body: ProductUpdate,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Update only the fields sent in the request (PATCH).

    Derived fields (end dates, status, flags) are recomputed afterwards.
    `name` can be changed but not cleared.
    """
    product = _get_owned(db, user, product_id)
    fields = body.model_dump(exclude_unset=True)
    if fields.get("name") is None:
        fields.pop("name", None)  # name can't be cleared
    apply_fields(product, fields)
    refresh_derived(product)
    db.commit()
    if {"name", "brand"} & fields.keys():
        # Chunk headers name the product, so rebuild them after a rename.
        index_documents_safely(db, product.documents, product)
    db.refresh(product)
    return product


@router.post("/{product_id}/replace", response_model=ProductOut)
def mark_replaced(product_id: uuid.UUID, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    """Mark a product as replaced (the "Replaced" button).

    Moves it to the Replaced page. It stays accessible and is never moved
    back automatically. Calling it twice is safe; `replaced_at` keeps the
    first date.
    """
    product = _get_owned(db, user, product_id)
    if product.status != ProductStatus.replaced:
        product.status = ProductStatus.replaced
        product.replaced_at = datetime.now(UTC)
        db.commit()
        db.refresh(product)
    return product


@router.post("/{product_id}/covers", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def add_cover(product_id: uuid.UUID, body: CoverIn, db: Session = Depends(get_db),
              user: User = Depends(current_user)):
    """Add a cover, e.g. this year's car insurance or a 10-year compressor cover.

    A renewal is just a new cover; the old one stays as history. The status is
    recomputed, so a product in Archive moves back to Active if the new cover
    is still running.

    Returns:
        The product with all its covers.
    """
    product = _get_owned(db, user, product_id)
    product.covers.append(Cover(user_id=user.id, **body.model_dump()))
    refresh_derived(product)
    db.commit()
    db.refresh(product)
    return product


@router.delete("/{product_id}/covers/{cover_id}", response_model=ProductOut)
def delete_cover(product_id: uuid.UUID, cover_id: uuid.UUID, db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    """Remove one cover (e.g. entered by mistake) and recompute the status.

    Raises:
        HTTPException 404: The cover isn't on this user's product.
    """
    product = _get_owned(db, user, product_id)
    cover = next((c for c in product.covers if c.id == cover_id), None)
    if cover is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Cover not found")
    product.covers.remove(cover)  # delete-orphan deletes the row
    refresh_derived(product)
    db.commit()
    db.refresh(product)
    return product
