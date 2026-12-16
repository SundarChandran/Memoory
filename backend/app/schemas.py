"""Request and response shapes for the API."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models import DocType, ExtractionStatus, LifespanSource, ProductStatus


class GoogleLogin(BaseModel):
    """Body of POST /auth/google."""
    credential: str  # the ID token from Google's sign-in button


class UserOut(BaseModel):
    """User data returned to the frontend."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str | None
    avatar_url: str | None


class ProductFields(BaseModel):
    """Product fields the user can set (or the LLM, after the user confirms).

    Shared by the create, update and response schemas.
    """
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
    """Body of POST /products. Only `name` is required."""
    name: str = Field(min_length=1, max_length=255)


class ProductUpdate(ProductFields):
    """Body of PATCH /products/{id}. Only the fields sent are changed."""
    name: str | None = Field(None, min_length=1, max_length=255)


class DocumentSummary(BaseModel):
    """Short form of a document, shown on a product card."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    doc_type: DocType
    mime_type: str


class ProductOut(ProductFields):
    """A product as returned by the API, including computed fields."""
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
    documents: list[DocumentSummary] = []   # bill, guarantee slip, ...
    created_at: datetime
    updated_at: datetime


class Question(BaseModel):
    """A question for a detail the bill didn't have."""
    field: str      # product field the answer goes into, e.g. "warranty_years"
    question: str   # text shown to the user


class DocumentOut(BaseModel):
    """One uploaded file and what was extracted from it.

    `fields` and `questions` are filled when `extraction_status` is "review".
    `error` explains a "failed" status.
    """
    id: uuid.UUID
    filename: str
    mime_type: str
    size_bytes: int
    doc_type: DocType
    extraction_status: ExtractionStatus
    error: str | None
    product_id: uuid.UUID | None
    fields: dict
    questions: list[Question]
    created_at: datetime


class UploadOut(BaseModel):
    """Result of POST /documents: one or more files read together as one product.

    `status` is "review" (fields and questions are ready) or "failed"
    (`error` says why; the user can still fill in the form by hand).
    """
    status: ExtractionStatus
    error: str | None
    fields: dict
    questions: list[Question]
    documents: list[DocumentOut]


class ConfirmUpload(BaseModel):
    """Body of POST /documents/confirm: the reviewed product and its files."""
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=5)
    product: ProductCreate


class AttachOut(BaseModel):
    """Result of adding documents to an existing product.

    `suggestions` holds values found on the new files for fields the product
    doesn't have yet (e.g. guarantee_years from a guarantee slip). Nothing is
    changed until the user applies them (PATCH /products/{id}).
    """
    documents: list[DocumentOut]
    suggestions: dict
    error: str | None


class AskIn(BaseModel):
    """Body of POST /ask. Leading/trailing spaces are removed before the length check."""
    model_config = ConfigDict(str_strip_whitespace=True)

    question: str = Field(min_length=3, max_length=500)


class SourceOut(BaseModel):
    """A source the answer cites: a piece of a document, or a product's facts."""
    id: str                          # "S1", matches the [S1] marker in the answer
    kind: str                        # "document" or "product"
    product_id: uuid.UUID | None
    product_name: str | None
    document_id: uuid.UUID | None    # set for kind "document": link to the file
    filename: str | None
    snippet: str                     # short text to show under the answer


class AskOut(BaseModel):
    """Answer from POST /ask. `found` is false when the documents don't say."""
    answer: str
    found: bool
    sources: list[SourceOut]
