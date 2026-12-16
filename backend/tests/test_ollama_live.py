"""The Ollama fallback against a REAL Ollama server (runs only in CI's Ollama job).

The mocked tests prove our code sends the right request. These prove the
part we can't mock: Ollama accepts our JSON schemas in `format` and replies
with JSON our validation can use. CI uses a tiny model (fast to download),
so we check the shape of the answers, not how clever they are.

Run locally:  docker compose --profile ollama up -d ollama
              OLLAMA_LIVE_URL=http://localhost:11434 pytest tests/test_ollama_live.py
"""
import os

import pytest

from app import llm
from app.llm import BillExtraction, LLMAnswer

LIVE_URL = os.environ.get("OLLAMA_LIVE_URL", "")
pytestmark = pytest.mark.skipif(not LIVE_URL, reason="set OLLAMA_LIVE_URL to test a real Ollama")

BILL = """RELIANCE DIGITAL - Chennai
Tax Invoice No: RD-2026-118
Date: 02/11/2026
LG 8 kg Front Load Washing Machine FHM1408
Qty 1   Amount Rs. 45,999.00
Warranty: 2 years. Motor warranty: 10 years."""


@pytest.fixture(autouse=True)
def ollama_only(monkeypatch):
    """No Claude key, so every call goes to the fallback."""
    monkeypatch.setattr(llm.settings, "anthropic_api_key", "")
    monkeypatch.setattr(llm.settings, "ollama_url", LIVE_URL)
    monkeypatch.setattr(llm.settings, "ollama_model", os.environ.get("OLLAMA_MODEL", "qwen2.5:0.5b"))


def test_bill_schema_is_accepted_and_the_reply_validates():
    result = llm.extract_bill([("bill.txt", BILL)])
    assert isinstance(result, BillExtraction)
    # Whatever the small model filled in passed the same Pydantic checks as Claude's.
    assert set(result.fields) <= set(llm.ExtractedBill.model_fields)


def test_answer_schema_is_accepted():
    answer = llm.answer_question(
        "When does the warranty end?",
        [("S1", "Product: LG washing machine. Warranty ends on 2028-11-02.")], "2026-12-16")
    assert isinstance(answer, LLMAnswer)
    assert answer.answer
