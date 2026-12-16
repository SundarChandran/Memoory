"""Documents API tests (needs Postgres). Storage, OCR and the LLM are mocked."""
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import EndpointConnectionError

from app.api import documents
from app.llm import BillExtraction, LLMError

PDF_BYTES = b"%PDF-1.4 fake bill"


@pytest.fixture
def s3():
    """A fake S3 client; tests can check what was uploaded."""
    client = MagicMock()
    with patch.object(documents, "get_s3", return_value=client):
        yield client


@pytest.fixture
def pipeline():
    """Fake OCR + LLM. Tests change `.return_value` / `.side_effect` as needed."""
    with patch("app.extraction.extract_text", return_value="bill text") as ocr, \
         patch("app.extraction.extract_bill") as llm_call:
        llm_call.return_value = BillExtraction(
            fields={"name": "LG Washing Machine", "store": "Chennai Electronics",
                    "cost": "45999.00", "purchase_date": "2026-11-02"},
            questions={"warranty_years": "How many years of warranty came with the washer?"},
        )
        yield ocr, llm_call


def upload(client, data=PDF_BYTES, name="LG bill.pdf"):
    return client.post("/documents", files={"file": (name, data, "application/pdf")})


def test_upload_extracts_fields_and_asks_for_missing_ones(make_user, s3, pipeline):
    client = make_user()
    r = upload(client)

    assert r.status_code == 201
    body = r.json()
    assert body["extraction_status"] == "review"
    assert body["filename"] == "LG_bill.pdf"
    assert body["fields"]["name"] == "LG Washing Machine"
    assert body["questions"] == [{"field": "warranty_years",
                                  "question": "How many years of warranty came with the washer?"}]
    # Stored under the user's folder, with the real type from the bytes.
    put = s3.put_object.call_args.kwargs
    assert put["Key"].endswith(f"/{body['id']}/LG_bill.pdf")
    assert put["ContentType"] == "application/pdf" and put["Body"] == PDF_BYTES


def test_confirm_creates_the_product_once(make_user, s3, pipeline):
    client = make_user()
    doc = upload(client).json()

    answers = {**doc["fields"], "warranty_years": "2"}  # the user answered the question
    r = client.post(f"/documents/{doc['id']}/confirm", json=answers)
    assert r.status_code == 201
    product = r.json()
    assert product["name"] == "LG Washing Machine"
    assert product["warranty_end_date"] == "2028-11-02"
    assert product["missing_fields"] == []

    saved = client.get(f"/documents/{doc['id']}").json()
    assert saved["extraction_status"] == "confirmed" and saved["product_id"] == product["id"]

    again = client.post(f"/documents/{doc['id']}/confirm", json=answers)
    assert again.status_code == 409


def test_failed_extraction_is_reported_not_raised(make_user, s3, pipeline):
    _, llm_call = pipeline
    llm_call.side_effect = LLMError("The AI service is unavailable right now.")
    r = upload(make_user())
    assert r.status_code == 201
    assert r.json()["extraction_status"] == "failed"
    assert r.json()["error"] == "The AI service is unavailable right now."


def test_empty_ocr_text_fails_with_a_hint(make_user, s3, pipeline):
    ocr, _ = pipeline
    ocr.return_value = ""
    body = upload(make_user()).json()
    assert body["extraction_status"] == "failed" and "clearer" in body["error"]


def test_rejects_wrong_type_empty_and_too_big(make_user, s3, pipeline, monkeypatch):
    client = make_user()
    assert upload(client, b"MZ\x90 not a bill", "bill.pdf").status_code == 415
    assert upload(client, b"").status_code == 400
    monkeypatch.setattr(documents.settings, "max_upload_mb", 1)
    assert upload(client, PDF_BYTES + b"x" * 1024 * 1024).status_code == 413
    s3.put_object.assert_not_called()


def test_storage_down_returns_503(make_user, s3, pipeline):
    s3.put_object.side_effect = EndpointConnectionError(endpoint_url="http://storage:8333")
    assert upload(make_user()).status_code == 503


def test_other_users_documents_are_hidden(make_user, s3, pipeline):
    owner, stranger = make_user(), make_user()
    doc_id = upload(owner).json()["id"]
    assert stranger.get(f"/documents/{doc_id}").status_code == 404
    assert stranger.post(f"/documents/{doc_id}/confirm", json={"name": "x"}).status_code == 404


def test_upload_needs_login(s3):
    from fastapi.testclient import TestClient

    from app.main import app
    assert upload(TestClient(app)).status_code == 401


@pytest.mark.parametrize(("raw", "safe"), [
    ("LG bill.pdf", "LG_bill.pdf"),
    ("../../etc/passwd", "passwd"),
    ("C:\\Users\\me\\bill (1).jpg", "bill_1_.jpg"),
    ("", "bill"),
    (None, "bill"),
])
def test_safe_filename(raw, safe):
    assert documents.safe_filename(raw) == safe
