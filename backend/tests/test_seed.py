"""Sample data command (needs Postgres). S3 is mocked; the embedder is the conftest fake."""
from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import func, select

from app import seed
from app.db import SessionLocal
from app.models import DocumentChunk, Product, ProductStatus, User

TODAY = date(2026, 12, 16)


@pytest.fixture
def user(make_user):
    make_user()
    with SessionLocal() as db:
        yield db.scalars(select(User).order_by(User.created_at.desc())).first()


def by_name(db, user_id):
    return {p.name: p for p in db.scalars(select(Product).where(Product.user_id == user_id))}


def test_seed_covers_every_case_and_is_repeatable(user):
    s3 = MagicMock()
    with SessionLocal() as db, patch.object(seed, "get_s3", return_value=s3):
        assert seed.seed(db, db.merge(user), TODAY) == 9
        assert seed.seed(db, db.merge(user), TODAY) == 0     # no duplicates on a second run

        p = by_name(db, user.id)
        assert (p["iPhone 15 128GB"].warranty_end_date - TODAY).days == 12   # expiring badge
        assert p["Aspire 7 Laptop"].status == ProductStatus.warranty_expired  # Archive
        assert p["Diet 3D 40i Air Cooler"].lifespan_exceeded
        assert p["Indus Induction Cooktop"].guarantee_end_date > TODAY       # green tick
        assert p["Z40 Earbuds"].guarantee_end_date < TODAY                   # guarantee over
        assert p["Z40 Earbuds"].status == ProductStatus.active               # warranty still on

        docs = sum(len(x.documents) for x in p.values())
        assert docs == 13 and s3.put_object.call_count == 13
        chunks = db.scalar(select(func.count()).where(DocumentChunk.user_id == user.id))
        assert chunks == 13   # every document indexed for Ask

        assert seed.remove(db, db.merge(user)) == 9
        assert by_name(db, user.id) == {}


def test_generated_pdf_has_readable_text():
    from app.ocr import PDF, extract_text
    pdf = seed.text_pdf(["Shop (sample)", "Total: Rs. 1,299.00"])
    assert extract_text(pdf, PDF).splitlines() == ["Shop (sample)", "Total: Rs. 1,299.00"]
