"""RAG tests: chunking, ranking, search SQL (needs Postgres), and the Ask API.

The embedder is the fake from conftest and the LLM is mocked.
"""
import uuid
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import func, select

from app import embeddings, rag
from app.db import SessionLocal
from app.embeddings import EmbeddingError
from app.llm import LLMAnswer, LLMError
from app.models import CoverKind, Document, DocumentChunk, DocType, Product, User
from app.products import apply_fields, refresh_derived

WASHER_BILL = """CHENNAI ELECTRONICS
Invoice No: INV-1042
Date: 02/11/2026
LG Front Load Washer 8kg FHM1408
Total: Rs 45,999.00"""

WASHER_SLIP = """LG ELECTRONICS INDIA
Inverter direct drive motor covered for 10 years
Replacement guarantee: 1 year"""

FRIDGE_BILL = """Reliance Digital
Invoice: RD-555
Samsung Double Door Refrigerator
Compressor warranty 10 years"""


# ---------- pure functions ----------

def test_short_text_is_one_chunk():
    assert rag.chunk_text("line one\n\n  line two  ") == ["line one\nline two"]
    assert rag.chunk_text("   \n ") == []


def test_long_text_splits_on_lines_with_one_line_overlap():
    lines = [f"item {i} " + "x" * 30 for i in range(10)]   # ~38 chars each
    chunks = rag.chunk_text("\n".join(lines), max_chars=100)
    assert all(len(c) <= 100 for c in chunks)
    assert len(chunks) > 1
    for first, second in zip(chunks, chunks[1:]):
        assert first.splitlines()[-1] == second.splitlines()[0]   # overlap
    assert all(line in "\n".join(chunks) for line in lines)      # nothing lost


def test_a_line_longer_than_a_chunk_is_cut():
    chunks = rag.chunk_text("y" * 250, max_chars=100)
    assert [len(c) for c in chunks] == [100, 100, 50]


def test_rrf_prefers_items_found_by_both_searches():
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    # a is first in one list only; b is second in both -> b wins.
    assert rag.reciprocal_rank_fusion([a, b, c], [b, c]) [0] == b


def test_keyword_terms_are_safe_for_tsquery():
    assert rag.keyword_terms("Is it covered? (motor) & INV-1042 | x") == \
        ["covered", "motor", "inv", "1042"]


def test_product_facts_include_calculated_dates():
    product = Product(name="LG Washer", brand="LG")
    apply_fields(product, {
        "purchase_date": date(2026, 11, 2), "warranty_years": Decimal(2), "cost": Decimal("45999.00"),
        "covers": [{"kind": CoverKind.part, "name": "Motor", "years": Decimal(10)},
                   {"kind": CoverKind.insurance, "end_date": date(2027, 1, 1),
                    "provider": "Acko", "policy_number": "P-1"}]})
    refresh_derived(product, today=date(2026, 12, 16))
    facts = rag.product_facts(product)
    assert "cover: warranty, 2 years, ends 2028-11-02" in facts
    assert "cover: Motor part cover, 10 years, ends 2036-11-02" in facts
    assert "cover: insurance, ends 2027-01-01, by Acko, policy P-1" in facts
    assert "₹45999.00" in facts and "status: Active" in facts


# ---------- database ----------

@pytest.fixture
def library(needs_db):
    """Two users: Sundar (washer with bill + slip, fridge) and a stranger (TV)."""
    with SessionLocal() as db:
        users = {}
        for key in ("sundar", "stranger"):
            sub = f"rag-{key}-{uuid.uuid4()}"
            users[key] = User(google_sub=sub, email=f"{sub}@example.com")
            db.add(users[key])
        db.flush()

        def product_with_docs(user, name, brand, docs, **fields):
            product = Product(user_id=user.id, name=name, brand=brand)
            apply_fields(product, fields)
            refresh_derived(product)
            db.add(product)
            db.flush()
            for i, (doc_type, text) in enumerate(docs):
                doc = Document(user_id=user.id, product_id=product.id, doc_type=doc_type,
                               file_key=f"{user.id}/{uuid.uuid4()}/{i}", filename=f"{name[:6]}{i}.pdf",
                               mime_type="application/pdf", size_bytes=10, ocr_text=text)
                db.add(doc)
                db.flush()
                rag.index_document(db, doc, product)
            return product

        washer = product_with_docs(users["sundar"], "LG Front Load Washer", "LG",
                                   [(DocType.bill, WASHER_BILL), (DocType.guarantee_card, WASHER_SLIP)],
                                   purchase_date=date(2026, 11, 2), warranty_years=Decimal(2),
                                   invoice_number="INV-1042")
        product_with_docs(users["sundar"], "Double Door Refrigerator", "Samsung",
                          [(DocType.bill, FRIDGE_BILL)])
        product_with_docs(users["stranger"], "Sony TV", "Sony",
                          [(DocType.bill, "Sony Bravia TV motor covered warranty INV-1042")])
        db.commit()
        yield {"sundar": users["sundar"].id, "stranger": users["stranger"].id,
               "washer": washer.id}
    with SessionLocal() as db:
        for user_id in (users["sundar"].id, users["stranger"].id):
            db.delete(db.get(User, user_id))
        db.commit()


def test_chunks_carry_a_product_header(library):
    with SessionLocal() as db:
        contents = db.scalars(select(DocumentChunk.content)
                              .where(DocumentChunk.user_id == library["sundar"])).all()
    assert any(c.startswith("Product: LG Front Load Washer (LG)\nDocument: guarantee slip")
               for c in contents)


def test_hybrid_search_finds_the_right_document(library):
    with SessionLocal() as db:
        top = rag.search_chunks(db, library["sundar"], "Is the washer motor covered?")[0]
        assert "motor covered for 10 years" in top.content
        exact = rag.search_chunks(db, library["sundar"], "INV-1042")[0]
        assert "INV-1042" in exact.content


def test_search_never_returns_another_users_documents(library):
    with SessionLocal() as db:
        found = rag.search_chunks(db, library["sundar"], "Sony Bravia TV motor INV-1042", k=20)
    assert found and all(c.user_id == library["sundar"] for c in found)
    assert not any("Sony" in c.content for c in found)


def test_search_falls_back_to_keywords_without_the_model(library, monkeypatch):
    def broken():
        raise EmbeddingError("model missing")
    monkeypatch.setattr(rag, "get_embedder", broken)
    with SessionLocal() as db:
        found = rag.search_chunks(db, library["sundar"], "compressor warranty")
    assert "Compressor warranty 10 years" in found[0].content


def test_reindexing_replaces_old_chunks(library):
    with SessionLocal() as db:
        doc = db.scalars(select(Document).where(Document.product_id == library["washer"])).first()
        before = db.scalar(select(func.count()).where(DocumentChunk.document_id == doc.id))
        rag.index_document(db, doc, doc.product)
        rag.index_document(db, doc, doc.product)
        db.commit()
        after = db.scalar(select(func.count()).where(DocumentChunk.document_id == doc.id))
    assert before == after == 1


# ---------- Ask API ----------

def login(user_id):
    from fastapi.testclient import TestClient

    from app import auth
    from app.main import app
    client = TestClient(app)
    client.cookies.set(auth.COOKIE_NAME, auth.create_session_token(user_id))
    return client


def test_ask_returns_only_the_sources_it_cites(library):
    answer = LLMAnswer(answer="Yes, the motor is covered for 10 years [S1]. Not sure [S99].",
                       found=True, source_ids=["S1"])
    with patch.object(rag, "answer_question", return_value=answer) as llm_call:
        r = login(library["sundar"]).post("/ask", json={"question": "Is the washer motor covered?"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "Yes, the motor is covered for 10 years [S1]. Not sure ."
    assert [s["id"] for s in body["sources"]] == ["S1"]
    source = body["sources"][0]
    assert source["kind"] == "document" and source["product_name"] == "LG Front Load Washer"
    assert source["snippet"].startswith("LG ELECTRONICS INDIA")   # header removed

    question, sources, today = llm_call.call_args.args
    ids = [sid for sid, _ in sources]
    assert ids[0] == "S1" and len(ids) == len(set(ids))
    facts = [text for _, text in sources if text.startswith("Product facts:")]
    assert len(facts) == 2    # small catalogue: all of Sundar's products, none of the stranger's
    assert not any("Sony" in text for _, text in sources)


def test_ask_not_found_has_no_sources(library):
    answer = LLMAnswer(answer="That isn't in your documents.", found=False, source_ids=["S1"])
    with patch.object(rag, "answer_question", return_value=answer):
        body = login(library["sundar"]).post("/ask", json={"question": "Where is my sofa bill?"}).json()
    assert body == {"answer": "That isn't in your documents.", "found": False, "sources": []}


def test_ask_with_no_documents_skips_the_llm(make_user):
    with patch.object(rag, "answer_question") as llm_call:
        body = make_user().post("/ask", json={"question": "Is my TV covered?"}).json()
    assert body["found"] is False and body["sources"] == []
    llm_call.assert_not_called()


def test_ask_llm_failure_is_503(library):
    with patch.object(rag, "answer_question", side_effect=LLMError("The AI service is unavailable")):
        r = login(library["sundar"]).post("/ask", json={"question": "Is the motor covered?"})
    assert r.status_code == 503 and r.json()["detail"] == "The AI service is unavailable"


def test_ask_validates_and_needs_login(library):
    assert login(library["sundar"]).post("/ask", json={"question": "  a "}).status_code == 422
    from fastapi.testclient import TestClient

    from app.main import app
    assert TestClient(app).post("/ask", json={"question": "Is it covered?"}).status_code == 401


def test_reindex_command_indexes_only_missing(library):
    from app.reindex import reindex
    with SessionLocal() as db:
        db.execute(DocumentChunk.__table__.delete().where(DocumentChunk.user_id == library["sundar"]))
        db.commit()
    docs, chunks = reindex()
    assert docs >= 3 and chunks >= 3
    assert reindex() == (0, 0)


def test_embedder_load_failure_is_an_embedding_error(monkeypatch):
    monkeypatch.setattr(embeddings, "_embedder", None)
    with patch("fastembed.TextEmbedding", side_effect=OSError("no network")), \
         pytest.raises(EmbeddingError):
        embeddings.get_embedder()
