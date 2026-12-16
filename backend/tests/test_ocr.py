"""OCR tests on synthetic bills (no real customer data)."""
import io
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.ocr import JPEG, PDF, PNG, OcrError, detect_type, extract_text

needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None,
                                     reason="Tesseract not installed")

BILL_LINES = ["CHENNAI ELECTRONICS", "Invoice No: INV-1042", "Date: 02/11/2026",
              "LG Front Load Washer 8kg", "Total: Rs 45,999.00"]


def bill_image() -> Image.Image:
    """Draw a simple fake bill."""
    image = Image.new("RGB", (1000, 450), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=32)
    for i, line in enumerate(BILL_LINES):
        draw.text((40, 40 + i * 80), line, fill="black", font=font)
    return image


def to_bytes(image: Image.Image, fmt: str) -> bytes:
    buf = io.BytesIO()
    image.save(buf, fmt)
    return buf.getvalue()


def text_pdf(text: str) -> bytes:
    """A tiny PDF with a real text layer, like an e-bill."""
    content = b"BT /F1 18 Tf 50 750 Td (" + text.encode() + b") Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    for number, body in enumerate(objects, 1):
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    return out + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"


def test_detect_type_uses_file_bytes_not_name():
    assert detect_type(b"%PDF-1.7 ...") == PDF
    assert detect_type(to_bytes(bill_image(), "JPEG")) == JPEG
    assert detect_type(to_bytes(bill_image(), "PNG")) == PNG
    assert detect_type(b"MZ\x90\x00 an .exe renamed to bill.pdf") is None


def test_pdf_text_layer_is_read_without_ocr():
    text = extract_text(text_pdf("Reliance Digital Invoice INV-77 Samsung TV Total 52990"), PDF)
    assert "Samsung TV" in text and "52990" in text


@needs_tesseract
def test_photo_is_read_with_ocr():
    text = extract_text(to_bytes(bill_image(), "PNG"), PNG)
    assert "INV-1042" in text and "45,999.00" in text


@needs_tesseract
def test_scanned_pdf_falls_back_to_ocr():
    text = extract_text(to_bytes(bill_image(), "PDF"), PDF)
    assert "CHENNAI ELECTRONICS" in text


def test_broken_files_give_a_readable_error():
    with pytest.raises(OcrError, match="PDF can't be opened"):
        extract_text(b"%PDF-1.4 garbage", PDF)
    with pytest.raises(OcrError, match="image can't be opened"):
        extract_text(b"\x89PNG\r\n\x1a\n garbage", PNG)
