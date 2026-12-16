"""Documents API: upload bills and slips, review, confirm as a product.

Flow for a new product:
  1. POST /documents             1-5 files (bill + guarantee slip, ...) -> S3 -> OCR
                                 -> one LLM call -> fields + questions
  2. (UI shows the fields and asks the questions for missing ones)
  3. POST /documents/confirm     reviewed fields + document ids -> new product
                                 (duplicate check first)

Later documents for an existing product:
  POST /products/{id}/documents  files are linked; values the product lacks
                                 come back as suggestions for the user to apply.

Nothing is saved as product data until the user confirms (the LLM only suggests).
"""
import re
import uuid
from pathlib import PurePath

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import settings
from app.db import get_db
from app.duplicates import reject_duplicates
from app.extraction import process_upload, suggest_updates
from app.models import Document, ExtractionStatus, Product, User
from app.ocr import detect_type
from app.products import apply_fields, refresh_derived
from app.rag import index_documents_safely
from app.schemas import AttachOut, ConfirmUpload, DocumentOut, ProductOut, UploadOut
from app.storage import get_s3

router = APIRouter(prefix="/documents", tags=["documents"])
product_router = APIRouter(prefix="/products", tags=["documents"])

MAX_FILENAME_CHARS = 100
MAX_FILES = 5   # a bill, a warranty card, a guarantee slip, ... per product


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


def _read_files(files: list[UploadFile]) -> list[tuple[UploadFile, bytes, str]]:
    """Read and check every file before anything is stored.

    All-or-nothing: if one file is bad, the whole upload is rejected, so the
    user never ends up with half an upload.

    Returns:
        (file, bytes, real MIME type) for each file.

    Raises:
        HTTPException 400: No files, too many, or an empty file.
        HTTPException 413: A file is larger than MAX_UPLOAD_MB.
        HTTPException 415: A file isn't a PDF, JPG or PNG (checked from its bytes).
    """
    if not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Upload 1 to {MAX_FILES} files")
    max_bytes = settings.max_upload_mb * 1024 * 1024
    checked = []
    for file in files:
        data = file.file.read(max_bytes + 1)  # one extra byte detects "too big"
        name = file.filename or "file"
        if not data:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{name} is empty")
        if len(data) > max_bytes:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                                f"{name} is larger than {settings.max_upload_mb} MB")
        mime_type = detect_type(data)
        if mime_type is None:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                                f"{name}: only PDF, JPG and PNG files are supported")
        checked.append((file, data, mime_type))
    return checked


def _store(db: Session, user: User, checked: list[tuple[UploadFile, bytes, str]],
           product_id: uuid.UUID | None = None) -> list[tuple[Document, bytes]]:
    """Put the files in S3 and create a Document row for each.

    Raises:
        HTTPException 503: File storage is down.
    """
    s3 = get_s3()
    stored = []
    for file, data, mime_type in checked:
        document_id = uuid.uuid4()
        filename = safe_filename(file.filename)
        # Key starts with the user id, so one user's files are easy to find or delete.
        file_key = f"{user.id}/{document_id}/{filename}"
        try:
            s3.put_object(Bucket=settings.s3_bucket, Key=file_key, Body=data,
                          ContentType=mime_type)
        except (BotoCoreError, ClientError) as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                                "File storage is unavailable. Please try again.") from exc
        document = Document(id=document_id, user_id=user.id, product_id=product_id,
                            file_key=file_key, filename=filename, mime_type=mime_type,
                            size_bytes=len(data))
        db.add(document)
        stored.append((document, data))
    db.commit()
    return stored


# Plain `def` (not async): OCR and the LLM call block, so FastAPI runs these
# in a worker thread and other requests aren't held up.
@router.post("", response_model=UploadOut, status_code=status.HTTP_201_CREATED)
def upload_documents(files: list[UploadFile] = File(...), db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    """Upload 1-5 files for ONE product (e.g. bill + guarantee slip) and read them.

    Returns:
        status "review" with combined fields and questions, or "failed" with
        an error the user can read (they can still fill in the form by hand).
        Each document also gets its type (bill, guarantee_card, ...).
    """
    stored = _store(db, user, _read_files(files))
    result = process_upload(db, stored)
    for document, _ in stored:
        db.refresh(document)
    return UploadOut(status=result.status, error=result.error, fields=result.fields,
                     questions=result.questions,
                     documents=[to_out(doc) for doc, _ in stored])


@router.post("/confirm", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def confirm_upload(body: ConfirmUpload,
                   allow_duplicate: bool = Query(False, description="User chose 'Save anyway'"),
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Save the reviewed details as a new product and link the uploaded files to it.

    The body is what the user saw and approved in the form (extracted values,
    their edits and their answers), validated like a manual "add product".

    Raises:
        HTTPException 404: A document isn't the user's.
        HTTPException 409: A document was already saved, or the product is a
            duplicate / possible duplicate (see app/duplicates.py).
    """
    documents = [_get_owned(db, user, doc_id) for doc_id in dict.fromkeys(body.document_ids)]
    if any(doc.product_id is not None for doc in documents):
        raise HTTPException(status.HTTP_409_CONFLICT, "These files were already saved as a product")

    fields = body.product.model_dump(exclude_none=True)
    reject_duplicates(db, user.id, fields, allow_similar=allow_duplicate)

    product = Product(user_id=user.id)
    apply_fields(product, fields)
    refresh_derived(product)
    db.add(product)
    db.flush()  # assigns product.id without committing yet
    for document in documents:
        document.product_id = product.id
        document.extraction_status = ExtractionStatus.confirmed
    db.commit()  # product and documents are saved together
    index_documents_safely(db, documents, product)  # make them searchable for Ask
    db.refresh(product)
    return product


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(document_id: uuid.UUID, db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    """Return one of the user's documents with its extraction result, or 404."""
    return to_out(_get_owned(db, user, document_id))


@router.get("/{document_id}/file")
def download_document(document_id: uuid.UUID, db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    """Send the original file, so the user can see their bill or slip.

    Goes through the API (not a public S3 link) so the ownership check applies.
    `inline` lets the browser show PDFs and images in a tab.

    Raises:
        HTTPException 404: Not the user's document.
        HTTPException 503: File storage is down.
    """
    document = _get_owned(db, user, document_id)
    try:
        obj = get_s3().get_object(Bucket=settings.s3_bucket, Key=document.file_key)
        data = obj["Body"].read()
    except (BotoCoreError, ClientError) as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "File storage is unavailable. Please try again.") from exc
    return Response(data, media_type=document.mime_type, headers={
        "Content-Disposition": f'inline; filename="{document.filename}"',
        "X-Content-Type-Options": "nosniff",
    })


@product_router.post("/{product_id}/documents", response_model=AttachOut,
                     status_code=status.HTTP_201_CREATED)
def attach_documents(product_id: uuid.UUID, files: list[UploadFile] = File(...),
                     db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Add documents to an existing product, e.g. a guarantee slip found later.

    The files are linked to the product right away. Values found on them that
    the product doesn't have yet come back as `suggestions`; the product
    itself is not changed until the user applies them.

    Raises:
        HTTPException 404: Not the user's product.
    """
    product = db.scalar(
        select(Product).where(Product.id == product_id, Product.user_id == user.id))
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")

    stored = _store(db, user, _read_files(files), product_id=product.id)
    result = process_upload(db, stored)
    for document, _ in stored:
        if document.extraction_status == ExtractionStatus.review:
            document.extraction_status = ExtractionStatus.confirmed  # already linked
    db.commit()
    index_documents_safely(db, [doc for doc, _ in stored], product)
    for document, _ in stored:
        db.refresh(document)
    return AttachOut(documents=[to_out(doc) for doc, _ in stored],
                     suggestions=suggest_updates(product, result.fields),
                     error=result.error)
