"""A2A agents: Bill Reader and Coverage Advisor.

The tests talk to the agents with the official A2A client, in-process: discover
the agent from its Agent Card, then send messages. The LLM and OCR are mocked;
the A2A plumbing, the auth and the Advisor -> Bill Reader handoff are real.

The Advisor's agent mode is tested with a scripted fake Claude (FakeClaude):
each test says which tools "Claude" calls, and checks what the tools returned
to it and what the user got back. Other Advisor tests run with no API key,
so they exercise the fixed-routing fallback.
"""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import anthropic

import anyio
import httpx
import pytest
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers.proto_helpers import get_data_parts, get_text_parts, new_message, new_raw_part, new_text_part
from a2a.types import Role, SendMessageRequest
from fastapi.testclient import TestClient

from app import clock
from app.agents import advisor, agent_loop, bill_reader
from app.config import settings
from app.llm import BillExtraction, LLMError
from app.main import app
from app.models import CoverKind
from app.rag import AskResult, Source
from tests.test_mcp import add_cover, add_product, new_token, user_id_of

BASE = "http://testserver"
PDF = b"%PDF-1.4 fake bill"      # enough for content sniffing; OCR itself is mocked


def in_process(token: str) -> httpx.AsyncClient:
    """An HTTP client that calls the app in-process, as the token's owner."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE,
                             headers={"Authorization": f"Bearer {token}"}, timeout=30)


def send(path: str, token: str, parts) -> tuple[str, dict]:
    """Discover the agent from its card, send one message, return (text, data) of the reply."""
    async def run():
        async with in_process(token) as http:
            card = await A2ACardResolver(http, BASE + path).get_agent_card()
            card.supported_interfaces[0].url = BASE + path      # the card names the public URL
            client = await create_client(card, client_config=ClientConfig(httpx_client=http, streaming=False))
            async for response in client.send_message(
                    SendMessageRequest(message=new_message(parts, role=Role.ROLE_USER))):
                reply = list(response.message.parts)
                return "\n".join(get_text_parts(reply)), next(iter(get_data_parts(reply)), {})
    return anyio.run(run)


@pytest.fixture(autouse=True)
def no_claude(monkeypatch):
    """No API key: the Advisor uses fixed routing unless a test gives it a FakeClaude."""
    monkeypatch.setattr(settings, "anthropic_api_key", "")


@pytest.fixture
def agents_in_process(monkeypatch):
    """The Advisor reaches the Bill Reader in-process instead of over the network."""
    monkeypatch.setattr(settings, "internal_api_url", BASE)
    monkeypatch.setattr(advisor, "http_client", in_process)


# ---------- Cards and auth ----------

@pytest.mark.parametrize("path", [advisor.PATH, bill_reader.PATH])
def test_agent_cards_are_public_and_describe_auth(needs_db, path):
    card = TestClient(app).get(path + "/.well-known/agent-card.json").json()
    assert card["name"].startswith("Memoory")
    assert card["supportedInterfaces"][0]["url"] == settings.public_api_url + path
    assert card["securitySchemes"]["memoory_token"]["httpAuthSecurityScheme"]["scheme"] == "bearer"
    assert card["skills"]


@pytest.mark.parametrize("path", [advisor.PATH, bill_reader.PATH])
def test_agents_need_a_token(needs_db, path):
    response = TestClient(app).post(path, json={"jsonrpc": "2.0", "id": 1, "method": "SendMessage"})
    assert response.status_code == 401


# ---------- Bill Reader ----------

def test_bill_reader_reads_a_file(make_user):
    token = new_token(make_user())
    fields = {"name": "LG Washing Machine", "cost": "45999.00", "store": "Croma",
              "purchase_date": "2026-01-10", "warranty_years": "2"}
    with patch.object(bill_reader.ocr, "extract_text", return_value="LG ... Rs 45,999") as ocr, \
            patch.object(bill_reader, "extract_bill", return_value=BillExtraction(fields=fields)) as llm:
        text, data = send(bill_reader.PATH, token, [new_raw_part(PDF, filename="bill.pdf")])

    assert text == "LG Washing Machine, ₹45,999 from Croma on 2026-01-10. 2-year warranty."
    assert data["fields"] == fields
    ocr.assert_called_once_with(PDF, "application/pdf")
    assert llm.call_args.args[0] == [("bill.pdf", "LG ... Rs 45,999")]


@pytest.mark.parametrize("parts, message", [
    ([new_text_part("hi")], "Send the bill as a PDF/JPEG/PNG file, or its text."),
    ([new_raw_part(b"not a bill", filename="x.txt")], "x.txt isn't a PDF, JPEG or PNG."),
])
def test_bill_reader_explains_what_it_needs(make_user, parts, message):
    assert send(bill_reader.PATH, new_token(make_user()), parts) == (message, {})


def test_bill_reader_reports_llm_trouble(make_user):
    with patch.object(bill_reader, "extract_bill", side_effect=LLMError("The AI service is unavailable.")):
        text, _ = send(bill_reader.PATH, new_token(make_user()), [new_text_part("INVOICE " * 10)])
    assert text == "The AI service is unavailable."


# ---------- Coverage Advisor ----------

def test_advisor_answers_with_the_covers_still_in_force(make_user):
    client = make_user()
    uid = user_id_of(client)
    swift = add_product(uid, "Swift VXi")
    add_cover(swift, CoverKind.insurance, provider="ICICI Lombard", policy_number="POL-3001")  # ends 2026-12-24
    fake = AskResult("Your Swift is insured with ICICI Lombard [S1].", found=True, sources=[
        Source(id="S1", kind="product", text="...", product_id=swift.id, product_name="Swift VXi")])

    with patch.object(advisor.rag, "ask", return_value=fake), \
            patch.object(clock, "today", return_value=date(2026, 12, 17)):
        text, data = send(advisor.PATH, new_token(client), [new_text_part("Is my car insured?")])

    assert text.startswith("Your Swift is insured with ICICI Lombard [S1].")
    assert "- Swift VXi: Insurance, ICICI Lombard, policy POL-3001, until 24 Dec 2026 (7 days left)" in text
    assert data["covers"][0]["days_left"] == 7


def test_advisor_never_shows_another_users_covers(make_user):
    alice, bob = make_user(), make_user()
    bobs = add_product(user_id_of(bob), "Bob's car")
    add_cover(bobs, CoverKind.insurance, provider="Secret Insurer")
    # Even if retrieval returned Bob's product id, the cover lookup is scoped to Alice.
    fake = AskResult("Hmm [S1].", found=True, sources=[
        Source(id="S1", kind="product", text="...", product_id=bobs.id, product_name="Bob's car")])
    with patch.object(advisor.rag, "ask", return_value=fake):
        text, data = send(advisor.PATH, new_token(alice), [new_text_part("Is my car insured?")])
    assert "Secret Insurer" not in text and data["covers"] == []


def test_advisor_hands_a_bill_to_the_bill_reader(make_user, agents_in_process):
    token = new_token(make_user())
    bought = clock.today() - timedelta(days=30)
    fields = {"name": "Godrej Fridge", "purchase_date": bought.isoformat(), "warranty_years": "1"}
    days_left = (bought.replace(year=bought.year + 1) - clock.today()).days
    with patch.object(bill_reader.ocr, "extract_text", return_value="Godrej fridge bill"), \
            patch.object(bill_reader, "extract_bill", return_value=BillExtraction(fields=fields)) as reader_llm, \
            patch.object(advisor.rag, "ask") as advisor_rag:
        text, _ = send(advisor.PATH, token, [new_raw_part(PDF, filename="fridge.pdf"),
                                              new_text_part("What cover do I get?")])

    reader_llm.assert_called_once()          # the Bill Reader agent did the reading...
    advisor_rag.assert_not_called()          # ...not the Advisor
    assert text.startswith("The Bill Reader agent read your bill: Godrej Fridge")
    assert "Warranty until" in text and f"({days_left} days left)" in text
    assert "It isn't saved yet" in text


def test_advisor_says_when_the_bill_reader_is_unreachable(make_user, monkeypatch):
    monkeypatch.setattr(settings, "internal_api_url", "http://127.0.0.1:9")   # nothing listens there
    text, _ = send(advisor.PATH, new_token(make_user()), [new_raw_part(PDF, filename="bill.pdf")])
    assert text == "I couldn't reach the Bill Reader agent. Please try again."


def test_a_damaged_file_gets_an_explanation_not_an_error(make_user, agents_in_process):
    """Found by running the agents for real: OCR's error used to crash the Bill Reader."""
    token = new_token(make_user())
    damaged = bill_reader.ocr.OcrError("This PDF can't be opened. Is it damaged or password-protected?")
    with patch.object(bill_reader.ocr, "extract_text", side_effect=damaged):
        text, _ = send(bill_reader.PATH, token, [new_raw_part(PDF, filename="bill.pdf")])
        assert text == "This PDF can't be opened. Is it damaged or password-protected?"
        advice, _ = send(advisor.PATH, token, [new_raw_part(PDF, filename="bill.pdf")])
        assert advice.startswith("The Bill Reader agent couldn't read this bill: This PDF can't be opened.")


# ---------- Coverage Advisor: agent mode ----------

def tool_use(name: str, **args):
    """A Claude response that calls one tool."""
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", id=f"call-{name}", name=name, input=args)])


def answer(text: str):
    """A Claude response with the final answer."""
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])


class FakeClaude:
    """Stands in for the Anthropic client: plays scripted responses and records each call."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        """Record what the Advisor sent (tools offered, messages so far), return the next response."""
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        if kwargs["tool_choice"]["type"] == "none":
            return answer("Out of steps.")
        return self.responses.pop(0)

    def tool_results(self, call: int) -> list[str]:
        """The tool results the Advisor sent to Claude in call number `call`."""
        return [r["content"] for r in self.calls[call]["messages"][-1]["content"]]

    def offered(self, call: int = 0) -> list[str]:
        """Names of the tools offered in call number `call`."""
        return [t["name"] for t in self.calls[call]["tools"]]


def test_agent_decides_to_hand_the_bill_to_the_bill_reader(make_user, agents_in_process):
    """Claude chooses the tools: read the attached bill over A2A, then check what the user owns."""
    client = make_user()
    add_product(user_id_of(client), "Whirlpool Fridge")
    token = new_token(client)
    fields = {"name": "Godrej Fridge", "purchase_date": clock.today().isoformat(), "warranty_years": "1"}
    claude = FakeClaude(tool_use("read_attached_bill"),
                        tool_use("search_my_bills", query="fridge"),
                        answer("Your new Godrej Fridge has a 1-year warranty. You already have a "
                               "Whirlpool Fridge [S1]."))
    with patch.object(agent_loop, "get_client", return_value=claude), \
            patch.object(bill_reader.ocr, "extract_text", return_value="Godrej fridge bill"), \
            patch.object(bill_reader, "extract_bill", return_value=BillExtraction(fields=fields)) as reader_llm:
        text, data = send(advisor.PATH, token, [new_raw_part(PDF, filename="fridge.pdf"),
                                                 new_text_part("Do I need this fridge's extended warranty?")])

    reader_llm.assert_called_once()                       # the Bill Reader agent did the reading
    assert claude.offered() == ["read_attached_bill", "search_my_bills", "covers_ending_soon"]
    assert "Warranty until" in claude.tool_results(1)[0]  # Claude got the end date worked out
    assert "Whirlpool Fridge" in claude.tool_results(2)[0]
    assert text == "Your new Godrej Fridge has a 1-year warranty. You already have a Whirlpool Fridge [S1]."
    assert data["mode"] == "agent"
    assert [s["tool"] for s in data["steps"]] == ["read_attached_bill", "search_my_bills"]
    assert data["steps"][0]["agent"] == "Memoory Bill Reader"
    assert data["bill"]["fields"] == fields
    assert data["sources"][0]["product_name"] == "Whirlpool Fridge"


def test_agent_answers_a_question_without_the_bill_reader(make_user):
    """No bill attached: the Bill Reader isn't even offered; invented citations are dropped."""
    client = make_user()
    swift = add_product(user_id_of(client), "Swift VXi")
    add_cover(swift, CoverKind.insurance, provider="ICICI Lombard")
    claude = FakeClaude(tool_use("search_my_bills", query="car insurance"),
                        answer("Your Swift VXi is insured with ICICI Lombard until 24 Dec 2026 [S1][S9]."))
    with patch.object(agent_loop, "get_client", return_value=claude):
        text, data = send(advisor.PATH, new_token(client), [new_text_part("Is my car insured?")])

    assert "read_attached_bill" not in claude.offered()
    assert "ICICI Lombard" in claude.tool_results(1)[0]
    assert text == "Your Swift VXi is insured with ICICI Lombard until 24 Dec 2026 [S1]."
    assert [s["id"] for s in data["sources"]] == ["S1"]


def test_agent_checks_what_ends_soon(make_user):
    client = make_user()
    add_product(user_id_of(client), "Sony TV", ends_in=10)
    add_product(user_id_of(client), "Old Mixer", ends_in=200)
    claude = FakeClaude(tool_use("covers_ending_soon", days=30), answer("Your Sony TV warranty ends soon."))
    with patch.object(agent_loop, "get_client", return_value=claude):
        send(advisor.PATH, new_token(client), [new_text_part("What ends this month?")])
    result = claude.tool_results(1)[0]
    assert "Sony TV" in result and "(10 days left)" in result and "Old Mixer" not in result


def test_agent_tools_only_see_the_users_own_bills(make_user):
    alice, bob = make_user(), make_user()
    add_product(user_id_of(bob), "Bob's Secret Car")
    claude = FakeClaude(tool_use("search_my_bills", query="car"), answer("I couldn't find a car."))
    with patch.object(agent_loop, "get_client", return_value=claude):
        send(advisor.PATH, new_token(alice), [new_text_part("Is my car insured?")])
    assert "Bob's Secret Car" not in claude.tool_results(1)[0]


def test_agent_must_answer_after_max_steps(make_user):
    """A model that keeps calling tools is stopped: the last round offers no tools."""
    client = make_user()
    claude = FakeClaude(*[tool_use("covers_ending_soon", days=30)] * agent_loop.MAX_STEPS)
    with patch.object(agent_loop, "get_client", return_value=claude):
        text, _ = send(advisor.PATH, new_token(client), [new_text_part("What ends soon?")])
    assert len(claude.calls) == agent_loop.MAX_STEPS + 1
    assert claude.calls[-1]["tool_choice"] == {"type": "none"}
    assert text == "Out of steps."


def test_agent_falls_back_to_fixed_routing_when_claude_is_down(make_user):
    client = make_user()
    down = FakeClaude()
    down.messages.create = lambda **_: (_ for _ in ()).throw(
        anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com")))
    fake = AskResult("Answered by the fallback.", found=True, sources=[])
    with patch.object(agent_loop, "get_client", return_value=down), \
            patch.object(advisor.rag, "ask", return_value=fake):
        text, data = send(advisor.PATH, new_token(client), [new_text_part("Is my car insured?")])
    assert text == "Answered by the fallback."
    assert data["mode"] == "fixed"
