"""Coverage Advisor agent: "Is my fridge compressor covered?", "My car insurance?"

Agent mode (normal): Claude plans with tools (agent_loop.py). It decides when to
search the user's bills, when to check what ends soon, and when to hand an
attached bill to the Bill Reader agent over A2A. That handoff is the
agent-to-agent part: the Advisor finds the Bill Reader through its Agent Card
and calls it on the user's behalf (with the user's token).

Fixed routing (fallback, when Claude can't be used):
- A question: answered from the user's own bills (the same RAG as Ask, which has
  the Ollama fallback), plus the covers still in force on those products.
- A bill: sent to the Bill Reader, then advice on the new purchase.
"""
import logging
from datetime import date

import anyio.to_thread
import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.utils.errors import A2AError
from a2a.helpers.proto_helpers import (get_data_parts, get_text_parts, new_data_part, new_message,
                                       new_text_part)
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types import AgentSkill, Part, Role, SendMessageRequest
from sqlalchemy import select

from app import clock, rag
from app.agents import agent_loop, bill_reader
from app.agents.common import build_card, caller
from app.config import settings
from app.db import SessionLocal
from app.llm import LLMError
from app.models import Cover, Product
from app.products import add_years

log = logging.getLogger(__name__)

PATH = "/a2a/advisor"
BILL_READER_TIMEOUT_SECONDS = 300     # OCR + LLM; up to a few minutes on the Ollama fallback

COVER_NAMES = {"warranty": "Warranty", "guarantee": "Guarantee", "extended_warranty": "Extended warranty",
               "part": "Part warranty", "insurance": "Insurance", "amc": "AMC"}

CARD = build_card(
    name="Memoory Coverage Advisor",
    description="Answers whether the user's purchases are still covered (warranty, guarantee, "
                "insurance, AMC) and what to do next. It plans its own steps: searches the user's "
                "bills, checks what ends soon, and has the Bill Reader agent read a new bill. "
                "The reply's JSON lists the steps it took.",
    path=PATH,
    input_modes=["text/plain", "application/pdf", "image/jpeg", "image/png"],
    skills=[
        AgentSkill(id="coverage-check", name="Am I covered?",
                   description="Answers a coverage question from the user's bills and lists the "
                               "covers still in force (until when, provider, policy number).",
                   tags=["warranty", "insurance", "amc", "coverage"],
                   examples=["Is my fridge compressor still covered?", "When does my car insurance end?"],
                   input_modes=["text/plain"], output_modes=["text/plain", "application/json"]),
        AgentSkill(id="new-bill-advice", name="Advice on a new bill",
                   description="Has the Bill Reader agent read a new bill, then says what cover "
                               "comes with the purchase and until when. Doesn't save it.",
                   tags=["bill", "warranty"], examples=["(attach invoice.pdf) What cover do I get with this?"],
                   input_modes=["application/pdf", "image/jpeg", "image/png"],
                   output_modes=["text/plain", "application/json"]),
    ],
)


def http_client(token: str) -> httpx.AsyncClient:
    """HTTP client for calling the Bill Reader as the user (tests swap this for an in-process one)."""
    return httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"},
                             timeout=BILL_READER_TIMEOUT_SECONDS)


async def ask_bill_reader(files: list[Part], token: str) -> tuple[str, dict]:
    """Send bill files to the Bill Reader agent over A2A.

    Discovery the A2A way: fetch its Agent Card, then call the endpoint the card names.
    The card has the public URL; inside the pod we use the internal one instead.

    Returns:
        The Bill Reader's summary text and its data ({"fields", "questions"}).

    Raises:
        A2AClientError / AgentCardResolutionError: The Bill Reader couldn't be reached.
    """
    base = settings.internal_api_url.rstrip("/") + bill_reader.PATH
    async with http_client(token) as http:
        card = await A2ACardResolver(http, base).get_agent_card()
        card.supported_interfaces[0].url = base
        client = await create_client(card, client_config=ClientConfig(httpx_client=http, streaming=False))
        request = SendMessageRequest(message=new_message(files, role=Role.ROLE_USER))
        async for response in client.send_message(request):
            if response.HasField("message"):
                parts = list(response.message.parts)
                data = next(iter(get_data_parts(parts)), {})
                return "\n".join(get_text_parts(parts)), data
    return "The Bill Reader didn't answer.", {}


def new_bill_advice(reader_text: str, data: dict) -> str:
    """What the Advisor tells the user about a bill the Bill Reader read."""
    fields = data.get("fields") or {}
    if not fields:
        return f"The Bill Reader agent couldn't read this bill: {reader_text}"
    lines = [f"The Bill Reader agent read your bill: {reader_text}"]
    bought = date.fromisoformat(fields["purchase_date"]) if fields.get("purchase_date") else None
    for key, label in (("warranty_years", "Warranty"), ("guarantee_years", "Guarantee")):
        if fields.get(key) and bought:
            end = add_years(bought, fields[key])
            state = "already ended" if end < clock.today() else f"{(end - clock.today()).days} days left"
            lines.append(f"{label} until {end:%d %b %Y} ({state}).")
    if bought is None:
        lines.append("The purchase date isn't on the bill; cover starts from it, so keep the bill safe.")
    lines.append("It isn't saved yet: upload it in Memoory to track it and get reminders before cover ends.")
    return "\n".join(lines)


def coverage_answer(user_id, question: str) -> tuple[str, dict]:
    """Answer from the user's bills, plus the covers in force on the products it's about.

    Returns:
        The reply text and the same as data (answer, sources, covers).
    """
    today = clock.today()
    with SessionLocal() as db:
        result = rag.ask(db, user_id, question)
        product_ids = {s.product_id for s in result.sources if s.product_id}
        rows = db.execute(
            select(Cover, Product).join(Product, Cover.product_id == Product.id)
            .where(Product.user_id == user_id, Product.id.in_(product_ids), Cover.end_date >= today)
            .order_by(Cover.end_date)).all() if product_ids else []
    covers = [{"product": p.name, "cover": COVER_NAMES[c.kind.value] + (f" ({c.name})" if c.name else ""),
               "provider": c.provider, "policy_number": c.policy_number,
               "end_date": c.end_date.isoformat(), "days_left": (c.end_date - today).days} for c, p in rows]
    text = result.answer
    if covers:
        text += "\n\nStill covered:\n" + "\n".join(
            f"- {c['product']}: {c['cover']}"
            + (f", {c['provider']}" if c["provider"] else "")
            + (f", policy {c['policy_number']}" if c["policy_number"] else "")
            + f", until {date.fromisoformat(c['end_date']):%d %b %Y} ({c['days_left']} days left)"
            for c in covers)
    elif product_ids:
        text += "\n\nNone of the covers on these products are still in force."
    data = {"answer": result.answer, "found": result.found, "covers": covers,
            "sources": [{"id": s.id, "product_name": s.product_name, "filename": s.filename}
                        for s in result.sources]}
    return text, data


async def fixed_route(files: list[Part], question: str, context: RequestContext,
                      read_bill) -> tuple[str, dict]:
    """The fallback: a bill goes to the Bill Reader, a question to RAG (no planning)."""
    if files:
        text, data = await read_bill()
        return text, {**data, "mode": "fixed"}
    text, data = await anyio.to_thread.run_sync(coverage_answer, caller(context.call_context), question)
    return text, {**data, "mode": "fixed"}


class AdvisorExecutor(AgentExecutor):
    """Replies with one message: advice text + the same as JSON data."""

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        """Agent mode first; fixed routing if Claude can't be used."""
        parts = list(context.message.parts)
        files = [p for p in parts if p.HasField("raw")]
        question = context.get_user_input().strip()[:500]
        token = context.call_context.state["token"]

        async def read_bill() -> tuple[str, dict]:
            """The Bill Reader reads the attached files; we add end dates and next steps."""
            reader_text, data = await ask_bill_reader(files, token)
            return new_bill_advice(reader_text, data), data

        try:
            if not files and len(question) < 3:
                text, data = "Ask about a purchase, e.g. \"Is my fridge still covered?\"", {}
            else:
                run = agent_loop.AgentRun(user_id=caller(context.call_context),
                                          read_bill=read_bill if files else None)
                try:
                    text = await agent_loop.agent_answer(run, question)
                    data = agent_loop.reply_data(run, text)
                except LLMError:
                    log.warning("Advisor agent mode unavailable; using fixed routing")
                    if files and run.bill is not None:     # already read before Claude failed
                        text, data = run.bill_text, {**run.bill, "mode": "fixed"}
                    else:
                        text, data = await fixed_route(files, question, context, read_bill)
        except (A2AError, httpx.HTTPError):   # unreachable, or it failed (A2AClientError is one too)
            text, data = "I couldn't reach the Bill Reader agent. Please try again.", {}
        except LLMError as exc:
            text, data = str(exc), {}
        out = [new_text_part(text)]
        if data:
            out.append(new_data_part(data, media_type="application/json"))
        await event_queue.enqueue_event(new_message(out, context_id=context.context_id))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        """Nothing to cancel: each request is answered in one go."""
