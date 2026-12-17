"""Database tables. See docs/decisions.md section 3 for the data model."""
import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

# bge-small-en-v1.5 produces 384-dimensional vectors.
EMBEDDING_DIM = 384


def _enum(e: type[enum.Enum], name: str) -> Enum:
    """Build a SQLAlchemy Enum column type stored as VARCHAR.

    We avoid native Postgres enums because adding a value later needs a
    special migration. The allowed values are checked in Python (SQLAlchemy
    and Pydantic), so adding a value needs no migration at all.
    """
    return Enum(e, name=name, native_enum=False, length=32,
                values_callable=lambda x: [m.value for m in x])


class ProductStatus(str, enum.Enum):
    """Where a product appears. Only one status at a time."""
    active = "active"
    warranty_expired = "warranty_expired"
    replaced = "replaced"


class LifespanSource(str, enum.Enum):
    """Who set the lifespan: the LLM estimate or the user."""
    llm = "llm"     # estimated by the Advisor agent
    user = "user"   # set or overridden by the user


class DocType(str, enum.Enum):
    """What kind of document was uploaded."""
    bill = "bill"
    warranty_card = "warranty_card"
    guarantee_card = "guarantee_card"
    extended_warranty = "extended_warranty"
    service_report = "service_report"
    other = "other"


class ExtractionStatus(str, enum.Enum):
    """Progress of a document through OCR, extraction and user review."""
    uploaded = "uploaded"
    processing = "processing"
    review = "review"        # waiting for the user to confirm
    confirmed = "confirmed"
    failed = "failed"


class CoverKind(str, enum.Enum):
    """What a cover is. One product can have many covers."""
    warranty = "warranty"                    # free repair, from the maker
    guarantee = "guarantee"                  # replacement
    extended_warranty = "extended_warranty"  # bought separately, after the maker's warranty
    part = "part"                            # one part only, e.g. "Compressor" for 10 years
    insurance = "insurance"                  # e.g. car insurance; renewed every year
    amc = "amc"                              # annual maintenance contract (e.g. AC service)


class TimestampMixin:
    """Adds a `created_at` column, set by the database."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())


class User(TimestampMixin, Base):
    """A person who logged in with Google. One profile per Google account."""
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    google_sub: Mapped[str] = mapped_column(String(255), unique=True)  # Google account id
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str | None] = mapped_column(String(255))
    avatar_url: Mapped[str | None] = mapped_column(Text)

    # passive_deletes: let Postgres ON DELETE CASCADE remove the rows.
    products: Mapped[list["Product"]] = relationship(back_populates="user", passive_deletes=True)


class Product(TimestampMixin, Base):
    """A household item the user bought, with its coverage and lifecycle.

    Derived fields (end dates, status, flags) are computed in
    `app/products.py`, not set directly by the API.
    """
    __tablename__ = "products"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True)

    # What it is
    name: Mapped[str] = mapped_column(String(255))
    brand: Mapped[str | None] = mapped_column(String(120))
    model: Mapped[str | None] = mapped_column(String(120))
    serial_number: Mapped[str | None] = mapped_column(String(120))
    category: Mapped[str | None] = mapped_column(String(80))

    # Purchase details (from the bill)
    purchase_date: Mapped[date | None] = mapped_column(Date)
    store: Mapped[str | None] = mapped_column(String(255))
    invoice_number: Mapped[str | None] = mapped_column(String(120))
    cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    discount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")

    # Coverage lives in the `covers` table (warranty, guarantee, insurance, ...).
    service_center_contact: Mapped[str | None] = mapped_column(Text)

    # Safe-usage lifespan
    lifespan_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    lifespan_source: Mapped[LifespanSource | None] = mapped_column(
        _enum(LifespanSource, "lifespan_source"))

    # Lifecycle
    status: Mapped[ProductStatus] = mapped_column(
        _enum(ProductStatus, "product_status"),
        default=ProductStatus.active, server_default=ProductStatus.active.value, index=True)
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Flags (independent of status)
    lifespan_exceeded: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false")
    missing_fields: Mapped[list[str]] = mapped_column(
        ARRAY(String(64)), default=list, server_default="{}")

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user: Mapped[User] = relationship(back_populates="products")
    documents: Mapped[list["Document"]] = relationship(
        back_populates="product", passive_deletes=True)
    # delete-orphan: removing a cover from this list deletes its row.
    covers: Mapped[list["Cover"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", passive_deletes=True,
        order_by="Cover.created_at")

    def main_cover(self, kind: "CoverKind") -> "Cover | None":
        """The product's own warranty or guarantee: the unnamed cover of that kind.

        Named covers (e.g. a "Compressor" part cover) are extra covers.
        """
        return next((c for c in self.covers if c.kind == kind and not c.name), None)

    # Read-only shortcuts, so the API and the UI can still show "warranty until".
    @property
    def warranty_years(self) -> Decimal | None:
        """Years of the main warranty, if any."""
        cover = self.main_cover(CoverKind.warranty)
        return cover.years if cover else None

    @property
    def warranty_end_date(self) -> date | None:
        """End of the main warranty, if known."""
        cover = self.main_cover(CoverKind.warranty)
        return cover.end_date if cover else None

    @property
    def guarantee_years(self) -> Decimal | None:
        """Years of the main guarantee, if any."""
        cover = self.main_cover(CoverKind.guarantee)
        return cover.years if cover else None

    @property
    def guarantee_end_date(self) -> date | None:
        """End of the main guarantee, if known."""
        cover = self.main_cover(CoverKind.guarantee)
        return cover.end_date if cover else None


class Cover(TimestampMixin, Base):
    """One cover of a product: warranty, guarantee, a part, insurance, AMC, ...

    The end date comes from one of two places:
    - `years` set: end = start + years (start defaults to the purchase date).
      Recomputed by `refresh_derived`, e.g. if the purchase date changes.
    - `years` empty: `end_date` is entered as-is (insurance policies have
      exact dates on the policy schedule).

    A renewal (e.g. next year's insurance) is a new row; old rows stay as history.
    """
    __tablename__ = "covers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)

    kind: Mapped[CoverKind] = mapped_column(_enum(CoverKind, "cover_kind"))
    name: Mapped[str | None] = mapped_column(String(120))        # e.g. "Compressor"
    provider: Mapped[str | None] = mapped_column(String(120))    # e.g. insurer
    policy_number: Mapped[str | None] = mapped_column(String(120))
    start_date: Mapped[date | None] = mapped_column(Date)        # None = purchase date
    years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    end_date: Mapped[date | None] = mapped_column(Date, index=True)  # notifications query this
    premium: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))

    product: Mapped[Product] = relationship(back_populates="covers")


class Document(TimestampMixin, Base):
    """One uploaded file. A product can have many (bill, warranty card, ...)."""
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Null until the user confirms the extracted product.
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)

    doc_type: Mapped[DocType] = mapped_column(
        _enum(DocType, "doc_type"), default=DocType.bill, server_default=DocType.bill.value)
    file_key: Mapped[str] = mapped_column(String(512), unique=True)  # object key in S3 storage
    filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)

    ocr_text: Mapped[str | None] = mapped_column(Text)
    extraction_status: Mapped[ExtractionStatus] = mapped_column(
        _enum(ExtractionStatus, "extraction_status"),
        default=ExtractionStatus.uploaded, server_default=ExtractionStatus.uploaded.value)
    # LLM result waiting for review: {"fields": {...}, "questions": [{field, question}]}.
    extracted: Mapped[dict | None] = mapped_column(JSONB)
    # Readable reason when extraction_status is "failed".
    error: Mapped[str | None] = mapped_column(Text)

    product: Mapped[Product | None] = relationship(back_populates="documents")
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan")


class DocumentChunk(TimestampMixin, Base):
    """A piece of a document's text plus its embedding, used for RAG search."""
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index"),
        # No HNSW index on purpose (dropped in migration 0005): HNSW finds the
        # nearest chunks across ALL users, then filters by user_id, so a user's
        # own chunks can be missed. Each user has only hundreds of chunks, so an
        # exact search over their rows (user_id index) is fast and always right.
        # Keyword search (migration 0003): same expression as app/rag.py uses.
        Index("ix_document_chunks_content_fts", text("to_tsvector('english', content)"),
              postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    # Copied from the document so every search can filter to one user's data.
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))

    document: Mapped[Document] = relationship(back_populates="chunks")


class Notification(TimestampMixin, Base):
    """An in-app alert, e.g. "Car insurance for Swift VXi ends on 24 Dec 2026".

    Created by the worker from the YAML rules (backend/rules/notifications.yaml).
    `dedupe_key` = rule + what it's about + due date, unique per user, so the
    daily run never creates the same alert twice, and a dismissed alert stays
    gone. A renewal has a new due date, so it can notify again next year.
    """
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key", name="uq_notifications_user_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True)
    # Set for cover rules (e.g. insurance ending); empty for product rules (lifespan).
    cover_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("covers.id", ondelete="CASCADE"), index=True)
    rule: Mapped[str] = mapped_column(String(64))          # rule name from the YAML file
    dedupe_key: Mapped[str] = mapped_column(String(255))
    message: Mapped[str] = mapped_column(Text)
    due_date: Mapped[date] = mapped_column(Date)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    product: Mapped[Product] = relationship()


class ApiToken(TimestampMixin, Base):
    """A personal access token that lets an AI assistant read the user's data over MCP.

    The user creates one in the app and pastes it into their AI tool once. We
    store only its SHA-256 hash, so a database leak doesn't leak usable tokens.
    (A fast hash is enough here: the token is 32 random bytes, not a password
    someone could guess.) Deleting the row revokes the token at once.
    """
    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))                     # e.g. "Claude Desktop"
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)  # sha256 hex
    prefix: Mapped[str] = mapped_column(String(16))                   # "mem_AbCd12", to tell tokens apart
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
