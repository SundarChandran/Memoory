"""Schema smoke tests against a real Postgres + pgvector (run after migrations)."""
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import engine
from app.models import (
    EMBEDDING_DIM, Document, DocumentChunk, Notification, Product,
    ProductStatus, User,
)


@pytest.fixture
def db(needs_db):
    # Each test runs in a transaction that is rolled back afterwards.
    conn = engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    trans.rollback()
    conn.close()


def _user(db: Session, n: int = 1) -> User:
    u = User(google_sub=f"sub-{n}", email=f"user{n}@example.com", name="Test")
    db.add(u)
    db.flush()
    return u


def test_product_defaults(db):
    u = _user(db)
    p = Product(user_id=u.id, name="Fridge", purchase_date=date(2020, 1, 1))
    db.add(p)
    db.flush()
    db.refresh(p)
    assert p.status == ProductStatus.active
    assert p.lifespan_exceeded is False
    assert p.missing_fields == []
    assert p.currency == "INR"


def test_vector_search_returns_closest_chunk_for_user(db):
    u = _user(db)
    doc = Document(user_id=u.id, file_key="u/1.pdf", filename="bill.pdf",
                   mime_type="application/pdf", size_bytes=10)
    db.add(doc)
    db.flush()
    near = [1.0] + [0.0] * (EMBEDDING_DIM - 1)
    far = [0.0, 1.0] + [0.0] * (EMBEDDING_DIM - 2)
    db.add_all([
        DocumentChunk(document_id=doc.id, user_id=u.id, chunk_index=0,
                      content="motor covered 10 years", embedding=near),
        DocumentChunk(document_id=doc.id, user_id=u.id, chunk_index=1,
                      content="store address", embedding=far),
    ])
    db.flush()
    best = db.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.user_id == u.id)
        .order_by(DocumentChunk.embedding.cosine_distance(near))
        .limit(1)
    ).one()
    assert best.content == "motor covered 10 years"


def test_vector_search_finds_own_chunks_even_when_others_are_closer(db):
    """Regression: an approximate (HNSW) index searched all users first and then
    filtered by user, so many closer chunks of OTHER users hid this user's."""
    from app.rag import vector_search
    me, other = _user(db, 1), _user(db, 2)
    query = [1.0] + [0.0] * (EMBEDDING_DIM - 1)
    mine = [0.6, 0.8] + [0.0] * (EMBEDDING_DIM - 2)
    for user, vector, count in ((other, query, 60), (me, mine, 1)):
        doc = Document(user_id=user.id, file_key=f"{user.id}/x.pdf", filename="x.pdf",
                       mime_type="application/pdf", size_bytes=1)
        db.add(doc)
        db.flush()
        db.add_all(DocumentChunk(document_id=doc.id, user_id=user.id, chunk_index=i,
                                 content="x", embedding=vector) for i in range(count))
    db.flush()
    found = vector_search(db, me.id, query, k=5)
    assert len(found) == 1


def test_no_approximate_vector_index_on_chunks(db):
    """Guard: HNSW / IVFFlat search all users' vectors before the user_id filter,
    so whether a user's chunks are found would depend on the query planner.
    Keep vector search exact per user (see app/models.py)."""
    from sqlalchemy import text
    approximate = db.scalars(text(
        "SELECT indexname FROM pg_indexes WHERE tablename = 'document_chunks' "
        "AND (indexdef ILIKE '%hnsw%' OR indexdef ILIKE '%ivfflat%')")).all()
    assert approximate == []


def test_notification_dedupe(db):
    u = _user(db)
    p = Product(user_id=u.id, name="TV")
    db.add(p)
    db.flush()

    def note():
        return Notification(user_id=u.id, product_id=p.id, rule="cover_ending",
                            dedupe_key=f"cover_ending:{p.id}:2027-01-01",
                            message="Warranty ends soon", due_date=date(2027, 1, 1))

    db.add(note())
    db.flush()
    db.add(note())
    with pytest.raises(IntegrityError):
        db.flush()
