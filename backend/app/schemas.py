"""Request and response shapes for the API."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models import LifespanSource, ProductStatus


class GoogleLogin(BaseModel):
    credential: str  # the ID token from Google's sign-in button


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str | None
    avatar_url: str | None


class ProductFields(BaseModel):
    """Fields a user (or the LLM, after user confirmation) can set."""
    brand: str | None = Field(None, max_length=120)
    model: str | None = Field(None, max_length=120)
    serial_number: str | None = Field(None, max_length=120)
    category: str | None = Field(None, max_length=80)

    purchase_date: date | None = None
    store: str | None = Field(None, max_length=255)
    invoice_number: str | None = Field(None, max_length=120)
    cost: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    discount: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    currency: str | None = Field(None, min_length=3, max_length=3)

    warranty_years: Decimal | None = Field(None, ge=0, le=50, decimal_places=1)
    guarantee_years: Decimal | None = Field(None, ge=0, le=50, decimal_places=1)
    service_center_contact: str | None = None

    lifespan_years: Decimal | None = Field(None, gt=0, le=100, decimal_places=1)


class ProductCreate(ProductFields):
    name: str = Field(min_length=1, max_length=255)


class ProductUpdate(ProductFields):
    """Only fields sent in the request are changed (PATCH)."""
    name: str | None = Field(None, min_length=1, max_length=255)


class ProductOut(ProductFields):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    currency: str
    warranty_end_date: date | None
    guarantee_end_date: date | None
    lifespan_source: LifespanSource | None
    status: ProductStatus
    replaced_at: datetime | None
    lifespan_exceeded: bool
    missing_fields: list[str]
    created_at: datetime
    updated_at: datetime
