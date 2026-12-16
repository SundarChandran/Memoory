"""LLM Gateway and question tests. Claude and Ollama are always mocked here
(test_ollama_live.py talks to a real Ollama in CI)."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import anthropic
import httpx
import pytest
import requests

from app import llm
from app.extraction import DEFAULT_QUESTIONS, build_questions
from app.llm import LLMError, build_prompt, clean_fields, extract_bill, parse_doc_types
from app.models import DocType


def fake_response(tool_input: dict | None):
    """Shape of an Anthropic Messages response with one tool_use block."""
    content = [] if tool_input is None else [SimpleNamespace(type="tool_use", input=tool_input)]
    return SimpleNamespace(content=content)


@pytest.fixture
def fake_client():
    client = MagicMock()
    with patch.object(llm, "get_client", return_value=client):
        yield client


# ---------- clean_fields ----------

def test_clean_fields_keeps_valid_values_and_drops_bad_ones():
    raw = {
        "name": "  LG Washing Machine ", "purchase_date": "2026-11-02", "cost": 45999,
        "warranty_years": 2, "store": "", "currency": "RUPEES",   # empty, invalid
        "guarantee_years": -1,                                     # invalid
        "questions": {"store": "Where?"}, "hack": "ignored",       # not product fields
    }
    assert clean_fields(raw) == {
        "name": "LG Washing Machine", "purchase_date": "2026-11-02",
        "cost": "45999", "warranty_years": "2",
    }


def test_clean_fields_drops_a_date_in_the_wrong_format():
    assert clean_fields({"name": "TV", "purchase_date": "02/11/2026"}) == {"name": "TV"}


# ---------- extract_bill ----------

def test_extract_bill_forces_the_tool_and_returns_fields(fake_client):
    fake_client.messages.create.return_value = fake_response({
        "name": "Samsung TV", "cost": 52990, "purchase_date": None, "store": "Croma",
        "warranty_years": None,
        "questions": {"purchase_date": "When did you buy the Samsung TV?", "x": 5},
        "documents": [{"index": 0, "doc_type": "bill"}, {"index": 1, "doc_type": "guarantee_card"}],
    })
    result = extract_bill([("bill.pdf", "bill text"), ("slip.png", "slip text")])

    assert result.fields == {"name": "Samsung TV", "cost": "52990", "store": "Croma"}
    assert result.questions == {"purchase_date": "When did you buy the Samsung TV?"}
    kwargs = fake_client.messages.create.call_args.kwargs
    assert kwargs["tool_choice"] == {"type": "tool", "name": "save_bill_details"}
    assert result.doc_types == {0: DocType.bill, 1: DocType.guarantee_card}
    content = kwargs["messages"][0]["content"]
    assert '<document index="1" filename="slip.png">\nslip text\n</document>' in content


def test_extract_bill_without_tool_answer_is_an_error(fake_client):
    fake_client.messages.create.return_value = fake_response(None)
    with pytest.raises(LLMError, match="didn't return"):
        extract_bill([("bill.pdf", "bill text")])


def test_api_errors_become_a_friendly_llm_error(fake_client):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    fake_client.messages.create.side_effect = anthropic.APIConnectionError(request=request)
    with pytest.raises(LLMError, match="unavailable"):
        extract_bill([("bill.pdf", "bill text")])


def test_missing_api_key_is_reported(monkeypatch):
    monkeypatch.setattr(llm.settings, "anthropic_api_key", "")
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        extract_bill([("bill.pdf", "bill text")])


# ---------- build_questions ----------

def test_questions_only_for_missing_fields_with_llm_wording():
    fields = {"name": "TV", "store": "Croma", "cost": "100.00"}
    questions = build_questions(fields, {"cover": "How long is the TV's warranty?"})
    assert questions == [
        {"field": "purchase_date", "question": DEFAULT_QUESTIONS["purchase_date"]},
        {"field": "cover", "question": "How long is the TV's warranty?"},
    ]


def test_questions_fall_back_to_defaults_for_blank_or_long_text():
    questions = build_questions({}, {"name": "  ", "cost": "?" * 500})
    assert [q["field"] for q in questions] == ["name", "purchase_date", "store", "cost", "cover"]
    assert questions[0]["question"] == DEFAULT_QUESTIONS["name"]
    assert questions[3]["question"] == DEFAULT_QUESTIONS["cost"]


def test_no_cover_question_when_the_bill_has_a_guarantee():
    fields = {"name": "Mixer", "store": "Vasanth & Co", "cost": "3500",
              "purchase_date": "2026-10-01", "guarantee_years": "1"}
    assert build_questions(fields, {"cover": "Warranty?"}) == []


def test_cover_question_mentions_warranty_or_guarantee_by_default():
    question = build_questions({"name": "TV"}, {})[-1]
    assert question["field"] == "cover"
    assert "warranty or a guarantee" in question["question"]


def test_doc_types_ignore_bad_entries():
    raw = [{"index": 0, "doc_type": "bill"}, {"index": 5, "doc_type": "bill"},
           {"index": 1, "doc_type": "receipt"}, "junk"]
    assert parse_doc_types(raw, 2) == {0: DocType.bill}
    assert parse_doc_types(None, 2) == {}


def test_prompt_shares_the_character_budget(monkeypatch):
    monkeypatch.setattr(llm, "MAX_BILL_CHARS", 20)
    prompt = build_prompt([("a.pdf", "A" * 100), ("b.png", "B" * 100)])
    assert prompt.count("A") == 10 and prompt.count("B") == 10


def test_clean_fields_keeps_valid_covers_one_by_one():
    raw = {"name": "AC", "covers": [
        {"kind": "part", "name": "Compressor", "years": 10},
        {"kind": "part", "name": "Fan"},                                   # no years or end
        {"kind": "spaceship", "years": 1},                                 # unknown kind
        {"kind": "insurance", "start_date": "2026-05-01", "end_date": "2027-04-30",
         "provider": "Acko", "premium": 9999},
    ]}
    assert clean_fields(raw)["covers"] == [
        {"kind": "part", "name": "Compressor", "years": "10"},
        {"kind": "insurance", "provider": "Acko", "start_date": "2026-05-01",
         "end_date": "2027-04-30", "premium": "9999"},
    ]
    assert "covers" not in clean_fields({"name": "AC", "covers": [{"kind": "part"}]})


# ---------- Ollama fallback ----------

OLLAMA_URL = "http://ollama:11434"


def ollama_reply(content: str, status: int = 200) -> MagicMock:
    """Shape of a requests.Response from Ollama's /api/chat (stream off)."""
    response = MagicMock(status_code=status)
    response.json.return_value = {"message": {"role": "assistant", "content": content}}
    response.raise_for_status.side_effect = (
        None if status < 400 else requests.HTTPError(f"{status} error"))
    return response


@pytest.fixture
def fake_ollama(monkeypatch):
    """Turn the fallback on and catch the HTTP call to Ollama."""
    monkeypatch.setattr(llm.settings, "ollama_url", OLLAMA_URL)
    with patch.object(llm.requests, "post") as post:
        yield post


def claude_down(fake_client):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    fake_client.messages.create.side_effect = anthropic.APIConnectionError(request=request)


def test_claude_down_falls_back_to_ollama_with_the_same_schema(fake_client, fake_ollama):
    claude_down(fake_client)
    fake_ollama.return_value = ollama_reply(json.dumps({
        "name": "LG Washer", "cost": 45999, "purchase_date": "2026-11-02", "store": None,
        "warranty_years": 2, "questions": {"store": "Where did you buy it?"},
        "documents": [{"index": 0, "doc_type": "bill"}],
    }))
    result = extract_bill([("bill.pdf", "bill text")])

    # Same validation as Claude's answer: empty store dropped, numbers as strings.
    assert result.fields == {"name": "LG Washer", "cost": "45999",
                             "purchase_date": "2026-11-02", "warranty_years": "2"}
    assert result.questions == {"store": "Where did you buy it?"}
    url, = fake_ollama.call_args.args
    payload = fake_ollama.call_args.kwargs["json"]
    assert url == f"{OLLAMA_URL}/api/chat"
    assert payload["format"] == llm.BILL_TOOL["input_schema"]   # constrained to the tool's schema
    assert payload["stream"] is False and payload["options"]["temperature"] == 0
    assert '<document index="0" filename="bill.pdf">' in payload["messages"][1]["content"]


def test_no_api_key_uses_ollama_alone(monkeypatch, fake_ollama):
    monkeypatch.setattr(llm.settings, "anthropic_api_key", "")
    fake_ollama.return_value = ollama_reply('{"answer": "Yes [S1].", "found": true, "source_ids": ["S1"]}')
    answer = llm.answer_question("Is it covered?", [("S1", "Warranty ends 2028")], "2026-12-16")
    assert answer == llm.LLMAnswer(answer="Yes [S1].", found=True, source_ids=["S1"])
    assert fake_ollama.call_args.kwargs["json"]["format"] == llm.ANSWER_TOOL["input_schema"]


def test_claude_working_never_calls_ollama(fake_client, fake_ollama):
    fake_client.messages.create.return_value = fake_response({"name": "TV", "documents": [],
                                                              "questions": {}})
    assert extract_bill([("bill.pdf", "text")]).fields == {"name": "TV"}
    fake_ollama.assert_not_called()


@pytest.mark.parametrize("failure", [
    requests.ConnectionError("refused"),   # Ollama not running
    requests.Timeout("slow"),              # CPU too slow for the timeout
])
def test_both_down_is_one_friendly_error(fake_client, fake_ollama, failure):
    claude_down(fake_client)
    fake_ollama.side_effect = failure
    with pytest.raises(LLMError, match="unavailable right now"):
        extract_bill([("bill.pdf", "bill text")])


@pytest.mark.parametrize("reply", [
    ollama_reply("not json"),
    ollama_reply('["a list", "not an object"]'),
    ollama_reply("{}", status=404),        # model not pulled yet
])
def test_bad_ollama_reply_is_an_error(fake_client, fake_ollama, reply):
    claude_down(fake_client)
    fake_ollama.return_value = reply
    with pytest.raises(LLMError):
        extract_bill([("bill.pdf", "bill text")])
