"""Bill Reader agent: send it a bill (PDF, JPEG or PNG, or the bill's text) and it
replies with the product, price, store, dates and warranty it found.

It only reads: nothing is saved. Same OCR + LLM pipeline as uploads in the app.
"""
import anyio.to_thread
from a2a.helpers.proto_helpers import new_data_part, new_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types import AgentSkill, Part

from app import ocr
from app.agents.common import build_card
from app.llm import LLMError, extract_bill

PATH = "/a2a/bill-reader"
MAX_FILES = 5
MAX_FILE_BYTES = 10 * 1024 * 1024    # same limit as uploads in the app

CARD = build_card(
    name="Memoory Bill Reader",
    description="Reads a purchase bill, invoice or warranty card and returns the product, "
                "brand, model, price, store, purchase date and warranty/guarantee years. "
                "Read-only: nothing is saved.",
    path=PATH,
    input_modes=["application/pdf", "image/jpeg", "image/png", "text/plain"],
    skills=[AgentSkill(
        id="read-bill",
        name="Read a bill",
        description="Extract product and warranty details from one bill and its warranty "
                    "card (send them as file parts, or send the bill's text).",
        tags=["bill", "invoice", "warranty", "ocr"],
        examples=["(attach invoice.pdf) Read this bill."],
        input_modes=["application/pdf", "image/jpeg", "image/png", "text/plain"],
        output_modes=["text/plain", "application/json"],
    )],
)


class BillReadError(Exception):
    """The request had no readable bill. The message is shown to the caller."""


def documents_from(parts: list[Part]) -> list[tuple[str, str]]:
    """(filename, text) for each document in the message: OCR for files, as-is for text.

    Raises:
        BillReadError: No document, too many, too big, or an unsupported file type.
    """
    files = [p for p in parts if p.HasField("raw")]
    texts = [p.text for p in parts if p.HasField("text") and len(p.text.strip()) > 30]
    if not files and not texts:
        raise BillReadError("Send the bill as a PDF/JPEG/PNG file, or its text.")
    if len(files) > MAX_FILES:
        raise BillReadError(f"Send at most {MAX_FILES} files.")
    documents = []
    for i, part in enumerate(files):
        name = part.filename or f"document-{i + 1}"
        if len(part.raw) > MAX_FILE_BYTES:
            raise BillReadError(f"{name} is larger than 10 MB.")
        kind = ocr.detect_type(part.raw)      # by content, not by the name or declared type
        if kind is None:
            raise BillReadError(f"{name} isn't a PDF, JPEG or PNG.")
        documents.append((name, ocr.extract_text(part.raw, kind)))
    documents += [(f"text-{i + 1}", text) for i, text in enumerate(texts)]
    return documents


def summary(fields: dict) -> str:
    """One readable line about what was found, e.g. "LG washer, ₹45,999 from Croma on 2026-01-10"."""
    if not fields:
        return "I couldn't find product details on this bill."
    parts = [fields.get("name") or "A product"]
    if fields.get("cost"):
        parts.append(f"₹{float(fields['cost']):,.0f}")
    if fields.get("store"):
        parts.append(f"from {fields['store']}")
    if fields.get("purchase_date"):
        parts.append(f"on {fields['purchase_date']}")
    line = ", ".join(parts[:2]) + (" " + " ".join(parts[2:]) if len(parts) > 2 else "")
    covers = [f"{fields[k]}-year {label}" for k, label in
              (("warranty_years", "warranty"), ("guarantee_years", "guarantee")) if fields.get(k)]
    return line + (". " + " and ".join(covers).capitalize() + "." if covers else ".")


class BillReaderExecutor(AgentExecutor):
    """Reads the bill in the message and replies with one message: a summary + the fields."""

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        """OCR and LLM run in a worker thread (both are blocking)."""
        try:
            documents = await anyio.to_thread.run_sync(documents_from, list(context.message.parts))
            result = await anyio.to_thread.run_sync(extract_bill, documents)
        except (BillReadError, ocr.OcrError, LLMError) as exc:   # explain, don't crash
            await event_queue.enqueue_event(new_message([new_text_part(str(exc))],
                                                        context_id=context.context_id))
            return
        data = {"fields": result.fields, "questions": result.questions}
        await event_queue.enqueue_event(new_message(
            [new_text_part(summary(result.fields)), new_data_part(data, media_type="application/json")],
            context_id=context.context_id))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        """Nothing to cancel: each request is answered in one go."""
