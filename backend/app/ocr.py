"""Turn an uploaded bill (PDF or photo) into plain text.

- PDF with a text layer (e.g. an e-bill from Amazon): read the text directly.
  Fast and exact, no OCR needed.
- Scanned PDF or photo: run Tesseract OCR on the page image.
"""
import io

import pypdfium2 as pdfium
import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError

PDF = "application/pdf"
JPEG = "image/jpeg"
PNG = "image/png"
ALLOWED_TYPES = (PDF, JPEG, PNG)

MAX_PDF_PAGES = 3      # bills are short; this caps OCR time
MIN_TEXT_CHARS = 30    # less than this from a PDF's text layer means it's a scan
OCR_DPI = 300          # Tesseract works best around 300 DPI
OCR_TIMEOUT_SECONDS = 30


class OcrError(Exception):
    """The file couldn't be read. The message is safe to show to the user."""


def detect_type(data: bytes) -> str | None:
    """Find the real file type from its first bytes ("magic numbers").

    We don't trust the browser's Content-Type or the file extension, because
    both are set by the client and can be wrong or faked.

    Args:
        data: The uploaded file's bytes.

    Returns:
        "application/pdf", "image/jpeg" or "image/png", or None if it's none of these.
    """
    if data.startswith(b"%PDF-"):
        return PDF
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    return None


def image_to_text(image: Image.Image) -> str:
    """Run Tesseract OCR on one image.

    Phone photos are often stored sideways with an EXIF "rotate me" tag, so we
    apply that first. Grayscale gives Tesseract a cleaner input.

    Raises:
        OcrError: Tesseract timed out or isn't installed.
    """
    image = ImageOps.grayscale(ImageOps.exif_transpose(image))
    try:
        return pytesseract.image_to_string(image, lang="eng", timeout=OCR_TIMEOUT_SECONDS)
    except RuntimeError as exc:  # pytesseract raises RuntimeError on timeout
        raise OcrError("Reading the bill took too long. Try a smaller or clearer image.") from exc
    except pytesseract.TesseractNotFoundError as exc:
        raise OcrError("OCR is not available on the server (Tesseract is not installed).") from exc


def pdf_to_text(data: bytes) -> str:
    """Read the text of the first few pages of a PDF.

    Uses the PDF's own text layer when it has one; otherwise renders each page
    to an image and runs OCR.

    Raises:
        OcrError: The PDF is damaged or password-protected.
    """
    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise OcrError("This PDF can't be opened. Is it damaged or password-protected?") from exc
    try:
        pages = [pdf[i] for i in range(min(len(pdf), MAX_PDF_PAGES))]
        text = "\n".join(page.get_textpage().get_text_bounded() for page in pages)
        if len(text.strip()) >= MIN_TEXT_CHARS:
            return text
        # Scanned PDF: the pages are just pictures, so OCR them.
        return "\n".join(
            image_to_text(page.render(scale=OCR_DPI / 72).to_pil()) for page in pages)
    finally:
        pdf.close()


def extract_text(data: bytes, mime_type: str) -> str:
    """Get the text of a bill, whatever its format.

    Args:
        data: File bytes.
        mime_type: One of ALLOWED_TYPES (from `detect_type`).

    Returns:
        The text, stripped. May be empty if nothing readable was found.

    Raises:
        OcrError: The file couldn't be read.
    """
    if mime_type == PDF:
        return pdf_to_text(data).strip()
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise OcrError("This image can't be opened. Try a JPG or PNG photo.") from exc
    return image_to_text(image).strip()
