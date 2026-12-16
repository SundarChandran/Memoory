"""Add sample products (with synthetic bill PDFs) to one user's account.

All data is made up: invented invoice numbers, stores and prices. Dates are
set relative to today, so the demo always shows every case: warranty ending
soon, cover ended (Archive), past lifespan, guarantee active, guarantee ended.

Usage (inside Docker; log in once with Google first so your user exists):
    docker compose exec backend python -m app.seed you@gmail.com
    docker compose exec backend python -m app.seed you@gmail.com --remove

Seeded products are marked by invoice numbers starting with "SEED-". Running
it twice doesn't create duplicates.
"""
import argparse
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.models import Document, DocType, ExtractionStatus, Product, User
from app.products import apply_fields, refresh_derived
from app.rag import index_documents_safely
from app.storage import get_s3

SEED_PREFIX = "SEED-"


@dataclass
class SeedDoc:
    """A synthetic document: its type and the lines printed on it."""
    doc_type: DocType
    lines: list[str]


@dataclass
class SeedProduct:
    """One sample product. `days_ago` = how long ago it was bought."""
    name: str
    brand: str
    model: str
    days_ago: int
    store: str
    cost: str
    warranty_years: str | None
    guarantee_years: str | None = None
    lifespan_years: str | None = None
    category: str = "electronics"
    extra_docs: list[SeedDoc] = field(default_factory=list)


SAMPLES = [
    # Warranty ends in ~12 days -> "Warranty ends in N days" badge.
    SeedProduct("iPhone 15 128GB", "Apple", "MTP03HN/A", 353, "Croma, T. Nagar", "69900", "1"),
    # Bought 16 months ago, 1-year warranty -> Archive.
    SeedProduct("Aspire 7 Laptop", "Acer", "A715-76G", 487, "Reliance Digital, Velachery",
                "58990", "1", category="computers"),
    SeedProduct("Rockerz 450 Headset", "boAt", "Rockerz 450", 189, "Amazon.in", "1499", "1"),
    # 6-month guarantee already over, warranty still on -> no green tick.
    SeedProduct("Z40 Earbuds", "Boult", "Z40", 229, "Flipkart", "1299", "1", guarantee_years="0.5"),
    # 6-month replacement guarantee still on -> green tick.
    SeedProduct("EnergyShroom PB300 Power Bank 10000mAh", "boAt", "PB300", 87, "Amazon.in", "999",
                "0.5", guarantee_years="0.5",
                extra_docs=[SeedDoc(DocType.guarantee_card, [
                    "boAt Lifestyle - Replacement Guarantee",
                    "Model: EnergyShroom PB300",
                    "6 months replacement guarantee from date of purchase.",
                    "Not covered: physical damage, water damage."])]),
    # Bought ~9.7 years ago, 8-year safe lifespan -> "Past expected lifespan" (Archive).
    SeedProduct("Diet 3D 40i Air Cooler", "Symphony", "Diet 3D 40i", 3545, "Vasanth & Co, Tambaram",
                "9499", "1", lifespan_years="8", category="appliances"),
    # 1-year product warranty over (Archive), compressor still covered: only in the card text.
    SeedProduct("1.5 Ton 5 Star Inverter Split AC", "Hitachi", "RSOG518HFEA", 640,
                "Vivek's, Anna Nagar", "46990", "1", lifespan_years="10", category="appliances",
                extra_docs=[SeedDoc(DocType.warranty_card, [
                    "Hitachi Air Conditioning - Warranty Card",
                    "Model: RSOG518HFEA",
                    "Comprehensive warranty: 1 year on the product.",
                    "Compressor warranty: 10 years from date of purchase.",
                    "Service centre: 1800 102 0124"])]),
    # Warranty ends in ~25 days -> badge; compressor covered for 10 years (card text).
    SeedProduct("236L Double Door Refrigerator", "Godrej", "RT EONVIBE 266B", 340,
                "Croma, Porur", "26490", "1", lifespan_years="12", category="appliances",
                extra_docs=[SeedDoc(DocType.warranty_card, [
                    "Godrej Appliances - Warranty Card",
                    "Model: RT EONVIBE 266B",
                    "Product warranty: 1 year. Compressor warranty: 10 years.",
                    "Gas charging free during compressor warranty."])]),
    # 1-year guarantee still on -> green tick.
    SeedProduct("Indus Induction Cooktop", "Preethi", "IC-125", 305, "Vasanth & Co, Tambaram",
                "3295", "1", guarantee_years="1", category="kitchen",
                extra_docs=[SeedDoc(DocType.guarantee_card, [
                    "Preethi Kitchen Appliances - Guarantee Card",
                    "Model: Indus IC-125",
                    "1 year replacement guarantee on manufacturing defects.",
                    "Coil and PCB covered. Glass top not covered."])]),
]


def _pdf_escape(text: str) -> str:
    """Escape the characters that are special inside a PDF text string."""
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def text_pdf(lines: list[str]) -> bytes:
    """Build a small one-page PDF with real text (opens in any browser).

    Hand-written PDF: catalog, page tree, one page, its text stream and the
    built-in Helvetica font, plus the cross-reference table of byte offsets.
    """
    stream = "BT /F1 12 Tf 50 780 Td 16 TL " + " ".join(
        f"({_pdf_escape(line)}) Tj T*" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return out


def bill_lines(sample: SeedProduct, bought: date, invoice: str) -> list[str]:
    """The text printed on a sample's bill."""
    lines = [
        sample.store.split(",")[0].upper(),
        "TAX INVOICE (sample data)",
        f"Invoice No: {invoice}",
        f"Date: {bought:%d/%m/%Y}",
        f"Item: {sample.brand} {sample.name}",
        f"Model: {sample.model}",
        f"Total: Rs. {Decimal(sample.cost):,.2f}",
    ]
    if sample.warranty_years:
        lines.append(f"Warranty: {sample.warranty_years} year(s) from date of purchase")
    return lines


def seed(db: Session, user: User, today: date | None = None) -> int:
    """Add the sample products to `user`, skipping ones already seeded.

    Each product gets a bill PDF (and sometimes a warranty or guarantee card)
    stored in S3, its text saved as OCR text, and is indexed for Ask.

    Returns:
        How many products were added.
    """
    today = today or datetime.now(UTC).date()
    s3 = get_s3()
    existing = set(db.scalars(select(Product.invoice_number).where(
        Product.user_id == user.id, Product.invoice_number.like(f"{SEED_PREFIX}%"))))
    added = 0
    for number, sample in enumerate(SAMPLES, 1):
        invoice = f"{SEED_PREFIX}{1000 + number}"
        if invoice in existing:
            continue
        bought = today - timedelta(days=sample.days_ago)
        product = Product(user_id=user.id)
        apply_fields(product, {
            "name": sample.name, "brand": sample.brand, "model": sample.model,
            "category": sample.category, "purchase_date": bought, "store": sample.store,
            "invoice_number": invoice, "cost": Decimal(sample.cost),
            "warranty_years": sample.warranty_years and Decimal(sample.warranty_years),
            "guarantee_years": sample.guarantee_years and Decimal(sample.guarantee_years),
            "lifespan_years": sample.lifespan_years and Decimal(sample.lifespan_years),
        })
        refresh_derived(product, today)
        db.add(product)
        db.flush()

        docs = [SeedDoc(DocType.bill, bill_lines(sample, bought, invoice)), *sample.extra_docs]
        documents = []
        for index, doc in enumerate(docs):
            document_id = uuid.uuid4()
            filename = f"{sample.brand}_{doc.doc_type.value}_{index + 1}.pdf".replace(" ", "_")
            key = f"{user.id}/{document_id}/{filename}"
            pdf = text_pdf(doc.lines)
            s3.put_object(Bucket=settings.s3_bucket, Key=key, Body=pdf,
                          ContentType="application/pdf")
            document = Document(id=document_id, user_id=user.id, product_id=product.id,
                                doc_type=doc.doc_type, file_key=key, filename=filename,
                                mime_type="application/pdf", size_bytes=len(pdf),
                                ocr_text="\n".join(doc.lines),
                                extraction_status=ExtractionStatus.confirmed)
            db.add(document)
            documents.append(document)
        db.commit()
        index_documents_safely(db, documents, product)
        added += 1
    return added


def remove(db: Session, user: User) -> int:
    """Delete the user's seeded products (their documents and chunks go too).

    The files in S3 are left behind; they are tiny and unreachable without
    their database rows.
    """
    products = db.scalars(select(Product).where(
        Product.user_id == user.id, Product.invoice_number.like(f"{SEED_PREFIX}%"))).all()
    for product in products:
        db.delete(product)
    db.commit()
    return len(products)


def main() -> None:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description="Add or remove sample products.")
    parser.add_argument("email", help="the Google account email you log in with")
    parser.add_argument("--remove", action="store_true", help="delete the sample products")
    args = parser.parse_args()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == args.email))
        if user is None:
            raise SystemExit(f"No user {args.email}. Log in once with Google, then run this again.")
        if args.remove:
            print(f"Removed {remove(db, user)} sample product(s).")
        else:
            print(f"Added {seed(db, user)} sample product(s).")


if __name__ == "__main__":
    main()
