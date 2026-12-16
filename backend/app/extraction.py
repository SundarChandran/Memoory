"""Bill pipeline: OCR -> LLM extraction -> questions for missing details.

Runs inside the upload request for now (the user waits a few seconds).
A later PR moves it to the background worker.
"""
import logging

from sqlalchemy.orm import Session

from app.llm import LLMError, extract_bill
from app.models import Document, ExtractionStatus
from app.ocr import OcrError, extract_text
from app.products import REQUIRED_FIELDS, find_missing

log = logging.getLogger("memoory.extraction")

# Fields we ask about when the bill doesn't have them. Name first: we need it to save.
QUESTION_FIELDS = ("name", *REQUIRED_FIELDS)

# Used when the LLM gave no usable question for a missing field.
DEFAULT_QUESTIONS = {
    "name": "What is the product?",
    "purchase_date": "When did you buy it?",
    "store": "Which shop or website did you buy it from?",
    "cost": "How much did it cost (in ₹)?",
    "warranty_years": "Does it have a warranty or a guarantee? For how many years?",
}
MAX_QUESTION_CHARS = 200


def build_questions(fields: dict, llm_questions: dict[str, str]) -> list[dict]:
    """List one question for each important field the bill didn't have.

    We decide *which* fields to ask about (from validated data), and use the
    LLM only for the wording. If its question is empty or too long, we use our
    default text. The cover question is asked only when the bill shows
    neither a warranty nor a guarantee.

    Args:
        fields: Validated fields from the bill.
        llm_questions: Field name -> the LLM's question.

    Returns:
        [{"field": "warranty_years", "question": "..."}, ...] in QUESTION_FIELDS order.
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


def process_document(db: Session, document: Document, data: bytes) -> None:
    """Read an uploaded bill and save the result for the user to review.

    On success the document moves to `review` with `extracted` set. On a
    known failure it moves to `failed` with a readable `error`; the user can
    still fill in the details by hand.

    Args:
        db: Database session (this function commits).
        document: The saved document row.
        data: The file bytes (already stored in S3).
    """
    document.extraction_status = ExtractionStatus.processing
    db.commit()
    try:
        text = extract_text(data, document.mime_type)
        if not text:
            raise OcrError("No text found on this bill. Try a clearer, well-lit photo.")
        document.ocr_text = text
        result = extract_bill(text)
    except (OcrError, LLMError) as exc:
        document.extraction_status = ExtractionStatus.failed
        document.error = str(exc)
        db.commit()
        return

    document.extracted = {
        "fields": result.fields,
        "questions": build_questions(result.fields, result.questions),
    }
    document.extraction_status = ExtractionStatus.review
    document.error = None
    db.commit()
    log.info("Document %s extracted, %d fields found", document.id, len(result.fields))
