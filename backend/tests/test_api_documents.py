"""Documents API tests (needs Postgres). Storage, OCR and the LLM are mocked."""
import uuid
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import EndpointConnectionError
from fastapi.testclient import TestClient

from app.api import documents
from app.llm import BillExtraction, LLMError
from app.main import app
from app.models import DocType

PDF_BYTES = b"%PDF-1.4 fake bill"
PNG_BYTES = b"\x89PNG\r\n\x1a\n fake slip"

WASHER = {"name": "LG Washing Machine", "brand": "LG", "store": "Chennai Electronics",
          "cost": "45999", "purchase_date": "2026-11-02", "invoice_number": "INV-1042"}


@pytest.fixture
def s3():
    """A fake S3 client; tests can check what was uploaded."""
    client = MagicMock()
    with patch.object(documents, "get_s3", return_value=client):
        yield client


@pytest.fixture
def pipeline():
    """Fake OCR + LLM. Tests change `.return_value` / `.side_effect` as needed."""
    with patch("app.extraction.extract_text", return_value="text") as ocr, \
         patch("app.extraction.extract_bill") as llm_call:
        llm_call.return_value = BillExtraction(
            fields=dict(WASHER),
            questions={"cover": "Did the washer come with a warranty or a guarantee?"},
            doc_types={0: DocType.bill},
        )
        yield ocr, llm_call


def upload(client, *files):
    """POST /documents with (name, bytes) pairs; defaults to one PDF bill."""
    files = files or (("LG bill.pdf", PDF_BYTES),)
    return client.post("/documents", files=[("files", (n, d, "application/octet-stream"))
                                            for n, d in files])


def confirm(client, upload_body, product=None, **params):
    ids = [d["id"] for d in upload_body["documents"]]
    return client.post("/documents/confirm", params=params,
                       json={"document_ids": ids, "product": product or upload_body["fields"]})


# ---------- upload ----------

def test_upload_extracts_fields_and_asks_for_missing_ones(make_user, s3, pipeline):
    r = upload(make_user())
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "review"
    assert body["fields"]["name"] == "LG Washing Machine"
    assert body["questions"] == [{"field": "cover",
                                  "question": "Did the washer come with a warranty or a guarantee?"}]
    doc = body["documents"][0]
    assert doc["filename"] == "LG_bill.pdf" and doc["doc_type"] == "bill"
    put = s3.put_object.call_args.kwargs
    assert put["Key"].endswith(f"/{doc['id']}/LG_bill.pdf")
    assert put["ContentType"] == "application/pdf"


def test_bill_and_guarantee_slip_are_read_together(make_user, s3, pipeline):
    _, llm_call = pipeline
    llm_call.return_value = BillExtraction(
        fields={**WASHER, "guarantee_years": "1"},
        doc_types={0: DocType.bill, 1: DocType.guarantee_card})
    body = upload(make_user(), ("bill.pdf", PDF_BYTES), ("slip.png", PNG_BYTES)).json()

    assert [d["doc_type"] for d in body["documents"]] == ["bill", "guarantee_card"]
    assert body["questions"] == []  # guarantee is enough cover
    # One LLM call with both files' text.
    (sent,), _ = llm_call.call_args
    assert [name for name, _ in sent] == ["bill.pdf", "slip.png"]
    assert s3.put_object.call_count == 2


def test_one_unreadable_file_does_not_block_the_others(make_user, s3, pipeline):
    ocr, llm_call = pipeline
    ocr.side_effect = ["bill text", ""]  # the second file has no text
    body = upload(make_user(), ("bill.pdf", PDF_BYTES), ("blurry.png", PNG_BYTES)).json()
    assert body["status"] == "review"
    assert [d["extraction_status"] for d in body["documents"]] == ["review", "failed"]
    assert "clearer" in body["documents"][1]["error"]
    (sent,), _ = llm_call.call_args
    assert len(sent) == 1


def test_llm_failure_is_reported_not_raised(make_user, s3, pipeline):
    _, llm_call = pipeline
    llm_call.side_effect = LLMError("The AI service is unavailable right now.")
    body = upload(make_user()).json()
    assert body["status"] == "failed"
    assert body["error"] == "The AI service is unavailable right now."


def test_single_unreadable_file_shows_its_own_reason(make_user, s3, pipeline):
    ocr, _ = pipeline
    ocr.return_value = ""
    body = upload(make_user()).json()
    assert body["status"] == "failed" and "clearer" in body["error"]


def test_bad_uploads_are_rejected_before_storing(make_user, s3, pipeline, monkeypatch):
    client = make_user()
    assert upload(client, ("bill.pdf", PDF_BYTES), ("virus.pdf", b"MZ\x90")).status_code == 415
    assert upload(client, ("bill.pdf", b"")).status_code == 400
    assert upload(client, *[(f"{i}.pdf", PDF_BYTES) for i in range(6)]).status_code == 400
    monkeypatch.setattr(documents.settings, "max_upload_mb", 1)
    assert upload(client, ("big.pdf", PDF_BYTES + b"x" * 1024 * 1024)).status_code == 413
    s3.put_object.assert_not_called()


def test_storage_down_returns_503(make_user, s3, pipeline):
    s3.put_object.side_effect = EndpointConnectionError(endpoint_url="http://storage:8333")
    assert upload(make_user()).status_code == 503


def test_upload_needs_login(s3):
    assert upload(TestClient(app)).status_code == 401


# ---------- confirm + duplicates ----------

def test_confirm_creates_the_product_with_all_its_documents(make_user, s3, pipeline):
    client = make_user()
    body = upload(client, ("bill.pdf", PDF_BYTES), ("slip.png", PNG_BYTES)).json()
    r = confirm(client, body, {**body["fields"], "warranty_years": "2"})
    assert r.status_code == 201
    product = r.json()
    assert product["warranty_end_date"] == "2028-11-02"
    assert product["missing_fields"] == []
    assert sorted(d["filename"] for d in product["documents"]) == ["bill.pdf", "slip.png"]

    listed = client.get("/products").json()[0]
    assert len(listed["documents"]) == 2

    # Saved documents are indexed for Ask right away.
    from sqlalchemy import func, select

    from app.db import SessionLocal
    from app.models import DocumentChunk
    with SessionLocal() as db:
        ids = [uuid.UUID(d["id"]) for d in product["documents"]]
        chunks = db.scalar(select(func.count()).where(DocumentChunk.document_id.in_(ids)))
    assert chunks == 2

    again = confirm(client, body)
    assert again.status_code == 409


def test_same_invoice_is_blocked_as_duplicate(make_user, s3, pipeline):
    client = make_user()
    assert confirm(client, upload(client).json()).status_code == 201

    r = confirm(client, upload(client).json(), allow_duplicate="true")
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "duplicate"   # "Save anyway" can't override this
    assert detail["message"].startswith("Duplicate entry")


def test_same_item_and_date_needs_confirmation(make_user, s3, pipeline):
    client = make_user()
    assert confirm(client, upload(client).json()).status_code == 201

    second = upload(client).json()
    other_invoice = {**second["fields"], "invoice_number": "INV-2001"}
    r = confirm(client, second, other_invoice)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "possible_duplicate"

    ok = confirm(client, second, other_invoice, allow_duplicate="true")
    assert ok.status_code == 201


def test_manual_add_checks_duplicates_too(make_user):
    client = make_user()
    item = {"name": "Mixer Grinder", "purchase_date": "2026-10-01"}
    assert client.post("/products", json=item).status_code == 201
    r = client.post("/products", json={**item, "name": "mixer grinder "})
    assert r.json()["detail"]["code"] == "possible_duplicate"
    # Different date -> different purchase, no warning.
    assert client.post("/products", json={**item, "purchase_date": "2026-10-05"}).status_code == 201


# ---------- attach later ----------

def test_guarantee_slip_added_later_suggests_only_missing_values(make_user, s3, pipeline):
    client = make_user()
    product = confirm(client, upload(client).json()).json()
    assert product["guarantee_years"] is None

    _, llm_call = pipeline
    llm_call.return_value = BillExtraction(
        fields={"guarantee_years": "1", "purchase_date": "2026-12-01", "name": "LG"},
        doc_types={0: DocType.guarantee_card})
    r = client.post(f"/products/{product['id']}/documents",
                    files=[("files", ("slip.png", PNG_BYTES, "image/png"))])
    assert r.status_code == 201
    body = r.json()
    # purchase_date is already set, so it's not suggested (never overwritten).
    assert body["suggestions"] == {"guarantee_years": "1"}
    assert body["documents"][0]["doc_type"] == "guarantee_card"
    assert body["documents"][0]["product_id"] == product["id"]

    docs = client.get(f"/products/{product['id']}").json()["documents"]
    assert len(docs) == 2


# ---------- access ----------

def test_download_returns_the_original_file(make_user, s3, pipeline):
    client = make_user()
    doc_id = upload(client).json()["documents"][0]["id"]
    s3.get_object.return_value = {"Body": MagicMock(read=lambda: PDF_BYTES)}
    r = client.get(f"/documents/{doc_id}/file")
    assert r.status_code == 200 and r.content == PDF_BYTES
    assert r.headers["content-type"] == "application/pdf"


def test_other_users_documents_and_products_are_hidden(make_user, s3, pipeline):
    owner, stranger = make_user(), make_user()
    body = upload(owner).json()
    doc_id = body["documents"][0]["id"]
    assert stranger.get(f"/documents/{doc_id}").status_code == 404
    assert stranger.get(f"/documents/{doc_id}/file").status_code == 404
    assert confirm(stranger, body).status_code == 404
    product_id = confirm(owner, body).json()["id"]
    r = stranger.post(f"/products/{product_id}/documents",
                      files=[("files", ("x.pdf", PDF_BYTES, "application/pdf"))])
    assert r.status_code == 404


@pytest.mark.parametrize(("raw", "safe"), [
    ("LG bill.pdf", "LG_bill.pdf"),
    ("../../etc/passwd", "passwd"),
    ("C:\\Users\\me\\bill (1).jpg", "bill_1_.jpg"),
    ("", "bill"),
    (None, "bill"),
])
def test_safe_filename(raw, safe):
    assert documents.safe_filename(raw) == safe


def test_warranty_card_added_later_suggests_a_part_cover_once(make_user, s3, pipeline):
    client = make_user()
    product = confirm(client, upload(client).json()).json()

    _, llm_call = pipeline
    llm_call.return_value = BillExtraction(
        fields={"covers": [{"kind": "part", "name": "Compressor", "years": "10"}]},
        doc_types={0: DocType.warranty_card})
    attach = lambda: client.post(f"/products/{product['id']}/documents",  # noqa: E731
                                 files=[("files", ("card.png", PNG_BYTES, "image/png"))]).json()
    suggestions = attach()["suggestions"]
    assert suggestions == {"covers": [{"kind": "part", "name": "Compressor", "years": "10"}]}

    # "Apply" = PATCH with the suggestions; covers in a PATCH are added.
    updated = client.patch(f"/products/{product['id']}", json=suggestions).json()
    part = [c for c in updated["covers"] if c["kind"] == "part"]
    assert part[0]["name"] == "Compressor" and part[0]["end_date"] == "2036-11-02"

    assert "covers" not in attach()["suggestions"]   # already there: not suggested again


def test_cover_endpoints(make_user, s3, pipeline):
    client = make_user()
    product = confirm(client, upload(client).json(), {**WASHER, "warranty_years": "1"}).json()

    bad = client.post(f"/products/{product['id']}/covers", json={"kind": "insurance"})
    assert bad.status_code == 422                       # needs years or an end date
    r = client.post(f"/products/{product['id']}/covers", json={
        "kind": "amc", "provider": "LG Care", "start_date": "2027-11-02", "end_date": "2028-11-01",
        "premium": "2499"})
    assert r.status_code == 201
    amc = next(c for c in r.json()["covers"] if c["kind"] == "amc")

    other = make_user()
    assert other.delete(f"/products/{product['id']}/covers/{amc['id']}").status_code == 404
    left = client.delete(f"/products/{product['id']}/covers/{amc['id']}").json()["covers"]
    assert [c["kind"] for c in left] == ["warranty"]
