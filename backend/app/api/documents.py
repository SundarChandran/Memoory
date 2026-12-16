"""Documents API: upload a bill, see what was extracted, confirm it as a product.

Flow:
  1. POST /documents             upload -> S3 -> OCR -> LLM -> status "review"
  2. (UI shows the fields and asks the questions for missing ones)
  3. POST /documents/{id}/confirm  the user's reviewed fields -> new product

Nothing is saved as a product until the user confirms (the LLM only suggests).
"""
import re
import uuid
from pathlib import PurePath

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import settings
from app.db import get_db
from app.extraction import process_document
from app.models import Document, ExtractionStatus, Product, User
from app.ocr import detect_type
from app.products import apply_fields, refresh_derived
from app.schemas import DocumentOut, ProductCreate, ProductOut
from app.storage import get_s3

router = APIRouter(prefix="/documents", tags=["documents"])

MAX_FILENAME_CHARS = 100


def safe_filename(name: str | None) -> str:
    """Make an uploaded file name safe to use in a storage key.

    Drops any folder part (e.g. "../../x"), keeps letters, digits, dots,
    dashes and underscores, and limits the length.

    Args:
        name: The name the browser sent, possibly None.

    Returns:
        A safe name such as "lg_bill.pdf", or "bill" if nothing is left.
    """
    base = PurePath((name or "").replace("\\", "/")).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned[-MAX_FILENAME_CHARS:] or "bill"


def to_out(document: Document) -> DocumentOut:
    """Build the API response for a document, unpacking `extracted`."""
    extracted = document.extracted or {}
    return DocumentOut(
        id=document.id,
        filename=document.filename,
        mime_type=document.mime_type,
        size_bytes=document.size_bytes,
        doc_type=document.doc_type,
        extraction_status=document.extraction_status,
        error=document.error,
        product_id=document.product_id,
        fields=extracted.get("fields", {}),
        questions=extracted.get("questions", []),
        created_at=document.created_at,
    )


def _get_owned(db: Session, user: User, document_id: uuid.UUID) -> Document:
    """Load a document only if it belongs to the user.

    Raises:
        HTTPException 404: Not found, or it belongs to someone else.
    """
    document = db.scalar(
        select(Document).where(Document.id == document_id, Document.user_id == user.id))
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return document


# A plain `def` (not async): OCR and the LLM call block, so FastAPI runs this
# in a worker thread and other requests aren't held up.
@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def upload_document(file: UploadFile = File(...), db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    """Upload a bill (PDF, JPG or PNG), store it, and extract its details.

    Returns:
        The document. Status "review" with fields and questions, or "failed"
        with an error the user can read (they can still fill the form by hand).

    Raises:
        HTTPException 400: Empty file.
        HTTPException 413: Larger than MAX_UPLOAD_MB.
        HTTPException 415: Not a PDF, JPG or PNG (checked from the file's bytes).
        HTTPException 503: File storage is down.
    """
    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = file.file.read(max_bytes + 1)  # read one extra byte to detect "too big"
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The file is empty")
    if len(data) > max_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"The file is larger than {settings.max_upload_mb} MB")
    mime_type = detect_type(data)
    if mime_type is None:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            "Only PDF, JPG and PNG files are supported")

    document_id = uuid.uuid4()
    filename = safe_filename(file.filename)
    # Key starts with the user id, so one user's files are easy to find or delete.
    file_key = f"{user.id}/{document_id}/{filename}"
    try:
        get_s3().put_object(Bucket=settings.s3_bucket, Key=file_key, Body=data,
                            ContentType=mime_type)
    except (BotoCoreError, ClientError) as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "File storage is unavailable. Please try again.") from exc

    document = Document(id=document_id, user_id=user.id, file_key=file_key,
                        filename=filename, mime_type=mime_type, size_bytes=len(data))
    db.add(document)
    db.commit()

    process_document(db, document, data)
    db.refresh(document)
    return to_out(document)


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(document_id: uuid.UUID, db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    """Return one of the user's documents with its extraction result, or 404."""
    return to_out(_get_owned(db, user, document_id))


@router.post("/{document_id}/confirm", response_model=ProductOut,
             status_code=status.HTTP_201_CREATED)
def confirm_document(document_id: uuid.UUID, body: ProductCreate,
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Save the reviewed details as a new product and link the bill to it.

    The body is what the user saw and approved in the form (extracted values,
    their edits and their answers), validated like a manual "add product".

    Raises:
        HTTPException 409: This document was already confirmed.
    """
    document = _get_owned(db, user, document_id)
    if document.extraction_status == ExtractionStatus.confirmed:
        raise HTTPException(status.HTTP_409_CONFLICT, "This bill was already saved as a product")

    product = Product(user_id=user.id)
    apply_fields(product, body.model_dump(exclude_none=True))
    refresh_derived(product)
    db.add(product)
    db.flush()  # assigns product.id without committing yet

    document.product_id = product.id
    document.extraction_status = ExtractionStatus.confirmed
    db.commit()  # product and document change are saved together
    db.refresh(product)
    return product
