"""Upload pipeline: OCR each file -> one LLM call for all of them -> questions.

One upload = one product. The user may send the bill plus a separate
warranty card or guarantee slip; their texts are read together.

Runs inside the upload request for now (the user waits a few seconds).
A later PR moves it to the background worker.
"""
import logging
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.llm import LLMError, extract_bill
from app.models import Document, ExtractionStatus, Product
from app.ocr import OcrError, extract_text
from app.products import REQUIRED_FIELDS, SHORTCUTS, find_missing

log = logging.getLogger("memoory.extraction")

# Fields we ask about when the documents don't have them. Name first: we need it to save.
QUESTION_FIELDS = ("name", *REQUIRED_FIELDS)

# Used when the LLM gave no usable question for a missing field.
DEFAULT_QUESTIONS = {
    "name": "What is the product?",
    "purchase_date": "When did you buy it?",
    "store": "Which shop or website did you buy it from?",
    "cost": "How much did it cost (in ₹)?",
    "cover": "Does it have a warranty or a guarantee? For how many years?",
}
MAX_QUESTION_CHARS = 200

# Fields a later document (e.g. a guarantee slip) may fill on an existing product.
SUGGESTABLE_FIELDS = ("brand", "model", "serial_number", "purchase_date", "store",
                      "invoice_number", "cost", *SHORTCUTS, "service_center_contact")


@dataclass
class UploadResult:
    """Outcome of reading one upload (one or more files)."""
    status: ExtractionStatus                 # review or failed
    error: str | None = None                 # readable reason when failed
    fields: dict = field(default_factory=dict)
    questions: list[dict] = field(default_factory=list)


def build_questions(fields: dict, llm_questions: dict[str, str]) -> list[dict]:
    """List one question for each important field the documents didn't have.

    We decide *which* fields to ask about (from validated data), and use the
    LLM only for the wording. If its question is empty or too long, we use our
    default text. The cover question is asked only when the documents show
    neither a warranty nor a guarantee.

    Args:
        fields: Validated fields from the documents.
        llm_questions: Field name -> the LLM's question.

    Returns:
        [{"field": "cover", "question": "..."}, ...] in QUESTION_FIELDS order.
    """
    missing = ({"name"} - fields.keys()) | set(find_missing(fields))
    questions = []
    for name in QUESTION_FIELDS:
        if name not in missing:
            continue
        text = (llm_questions.get(name) or "").strip()
        if not 0 < len(text) <= MAX_QUESTION_CHARS:
            text = DEFAULT_QUESTIONS[name]
        questions.append({"field": name, "question": text})
    return questions


def process_upload(db: Session, files: list[tuple[Document, bytes]]) -> UploadResult:
    """Read all files of one upload and save the result for the user to review.

    Each file is OCR'd on its own; a file that can't be read is marked
    `failed` with its error, and the others still go to the LLM. Only if no
    file has text, or the LLM fails, does the whole upload fail. Even then
    the user can fill in the form by hand.

    Args:
        db: Database session (this function commits).
        files: The saved documents with their bytes (already in S3).

    Returns:
        The combined result: fields and questions, or an error.
    """
    texts: list[tuple[Document, str]] = []
    for document, data in files:
        document.extraction_status = ExtractionStatus.processing
        try:
            text = extract_text(data, document.mime_type)
            if not text:
                raise OcrError("No text found. Try a clearer, well-lit photo.")
        except OcrError as exc:
            document.extraction_status = ExtractionStatus.failed
            document.error = str(exc)
            continue
        document.ocr_text = text
        texts.append((document, text))
    db.commit()

    if not texts:
        # With one file, show its own reason; with several, a summary.
        error = files[0][0].error if len(files) == 1 else "None of the files could be read."
        return UploadResult(ExtractionStatus.failed, error)

    try:
        result = extract_bill([(doc.filename, text) for doc, text in texts])
    except LLMError as exc:
        for doc, _ in texts:
            doc.extraction_status = ExtractionStatus.failed
            doc.error = str(exc)
        db.commit()
        return UploadResult(ExtractionStatus.failed, str(exc))

    questions = build_questions(result.fields, result.questions)
    extracted = {"fields": result.fields, "questions": questions}
    for index, (doc, _) in enumerate(texts):
        doc.extracted = extracted
        doc.doc_type = result.doc_types.get(index, doc.doc_type)
        doc.extraction_status = ExtractionStatus.review
        doc.error = None
    db.commit()
    log.info("Upload of %d file(s) extracted, %d fields found", len(files), len(result.fields))
    return UploadResult(ExtractionStatus.review, None, result.fields, questions)


def suggest_updates(product: Product, fields: dict) -> dict:
    """Pick the values from a new document that the product doesn't have yet.

    We never overwrite what the product already has: the user decides. So a
    guarantee slip uploaded later can *fill* `guarantee_years`, but can't
    silently change the purchase date. New covers (e.g. a compressor cover
    on a warranty card) are suggested under "covers" unless the product
    already has a cover of the same kind and name.

    Args:
        product: The existing product.
        fields: Validated fields from the new document(s).

    Returns:
        Field name -> suggested value, only for empty product fields.
    """
    suggestions = {
        name: fields[name] for name in SUGGESTABLE_FIELDS
        if name in fields and getattr(product, name) is None
    }
    have = {(c.kind.value, (c.name or "").lower()) for c in product.covers}
    new_covers = [c for c in fields.get("covers", [])
                  if (c["kind"], (c.get("name") or "").lower()) not in have]
    if new_covers:
        suggestions["covers"] = new_covers
    return suggestions
