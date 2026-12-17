"""MCP server: lets an AI assistant (Claude Desktop, Claude Code, any MCP client)
read the user's purchases, covers and reminders, and ask questions about their bills.

Served by the backend at POST /mcp (https://<domain>/api/mcp in production),
over MCP's "streamable HTTP" transport.

Security:
- Every request needs `Authorization: Bearer mem_...`, a personal access token
  the user created in the app (app/tokens.py). No token, no data: 401.
- Each tool sees only the token owner's data (every query filters by user_id).
- All tools are read-only. An AI assistant can be tricked by text in a web page
  or a document (prompt injection); read-only tools mean the worst case is
  reading your own data, never changing or deleting it.
"""
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Literal

import anyio.to_thread
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, false, or_, select
from sqlalchemy.orm import Session, selectinload
from starlette.types import Receive, Scope, Send

from app import clock, rag
from app.db import SessionLocal
from app.llm import LLMError
from app.models import Cover, Notification, Product, ProductStatus
from app.tokens import user_for_token

# Where the auth check leaves the user id for the tools (in the request's ASGI scope).
USER_KEY = "memoory_user_id"
MAX_RESULTS = 50

STATUS_FILTER = {
    "active": [ProductStatus.active],
    "archive": [ProductStatus.warranty_expired],   # every cover has ended
    "replaced": [ProductStatus.replaced],
    "all": list(ProductStatus),
}

COVER_NAMES = {
    "warranty": "Warranty", "guarantee": "Guarantee", "extended_warranty": "Extended warranty",
    "part": "Part warranty", "insurance": "Insurance", "amc": "AMC",
}

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                            openWorldHint=False)

mcp = MCPServer(
    name="Memoory",
    title="Memoory",
    description="Your purchases, always remembered.",
    version="1.0.0",
    instructions=(
        "Memoory keeps track of a household's purchases: bills, warranties, guarantees, "
        "insurance and AMCs, with reminders before they end. All tools are read-only. "
        "Dates are YYYY-MM-DD in India time; amounts are in INR. Start with search_products "
        "or upcoming_expiries; use ask_my_bills for questions the bill text can answer "
        "(e.g. what a warranty covers)."
    ),
)


# ---------- Tool results (also the tools' structured output schemas) ----------

class CoverInfo(BaseModel):
    """One cover on a product."""
    kind: str                     # e.g. "Warranty", "Insurance"
    name: str | None              # part name, e.g. "Compressor"
    provider: str | None
    policy_number: str | None
    end_date: date | None
    ended: bool


class ProductInfo(BaseModel):
    """A product with its covers."""
    id: str
    name: str
    brand: str | None
    model: str | None
    status: str                   # active / archive / replaced
    purchase_date: date | None
    store: str | None
    cost_inr: float | None
    covers: list[CoverInfo]
    missing_details: list[str]


class Expiry(BaseModel):
    """A cover ending soon."""
    product_id: str
    product_name: str
    cover: str
    end_date: date
    days_left: int


class Reminder(BaseModel):
    """An unread reminder from the bell."""
    message: str
    due_date: date
    product_name: str


class AnswerSource(BaseModel):
    """Where part of an answer came from."""
    id: str                       # "S1", as cited in the answer
    product_name: str | None
    filename: str | None          # None when the source is the product's saved details


class Answer(BaseModel):
    """An answer from the user's own documents, with its sources."""
    answer: str
    found: bool
    sources: list[AnswerSource]


# ---------- Helpers ----------

def user_id_from(ctx: Context) -> uuid.UUID:
    """The token owner, set by `TokenAuth` for this request.

    Raises:
        ToolError: No authenticated request (shouldn't happen behind TokenAuth).
    """
    request = ctx.request_context.request
    user_id = getattr(request, "scope", {}).get(USER_KEY) if request is not None else None
    if user_id is None:
        raise ToolError("Not authenticated.")
    return user_id


def status_label(status: ProductStatus) -> str:
    """The app's tab name for a status."""
    return "archive" if status == ProductStatus.warranty_expired else status.value


def cover_info(cover: Cover, today: date) -> CoverInfo:
    """A cover as a tool result."""
    return CoverInfo(kind=COVER_NAMES[cover.kind.value], name=cover.name, provider=cover.provider,
                     policy_number=cover.policy_number, end_date=cover.end_date,
                     ended=cover.end_date is not None and cover.end_date < today)


def product_info(product: Product, today: date) -> ProductInfo:
    """A product as a tool result."""
    return ProductInfo(
        id=str(product.id), name=product.name, brand=product.brand, model=product.model,
        status=status_label(product.status), purchase_date=product.purchase_date,
        store=product.store, cost_inr=float(product.cost) if product.cost is not None else None,
        covers=[cover_info(c, today) for c in sorted(product.covers, key=lambda c: (c.end_date is None, c.end_date))],
        missing_details=list(product.missing_fields))


# ---------- Tools (sync: the SDK runs them in a worker thread) ----------

def word_matches(word: str) -> ColumnElement[bool]:
    """SQL condition: `word` appears in the product's details or in one of its covers.

    Product: name, brand, model, store. Cover: its type ("Insurance", "AMC"...),
    name, provider, policy number. Case-insensitive, part of a word is enough.
    """
    # Escape LIKE's wildcards so "50%" or "a_b" are searched literally.
    like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    kinds = [kind for kind, label in COVER_NAMES.items() if word in label.lower()]
    cover_match = or_(Cover.name.ilike(like, escape="\\"), Cover.provider.ilike(like, escape="\\"),
                      Cover.policy_number.ilike(like, escape="\\"),
                      Cover.kind.in_(kinds) if kinds else false())
    return or_(*(column.ilike(like, escape="\\") for column in
                 (Product.name, Product.brand, Product.model, Product.store)),
               Product.covers.any(cover_match))


def find_products(db: Session, user_id: uuid.UUID, query: str, status: str) -> list[ProductInfo]:
    """Products matching every word of the search text, with the given status.

    "car insurance" finds a product whose cover is car insurance even when the
    product itself is just called "Swift VXi": each word may match a different
    field (see `word_matches`).
    """
    stmt = (select(Product).where(Product.user_id == user_id,
                                  Product.status.in_(STATUS_FILTER[status]))
            .options(selectinload(Product.covers)).order_by(Product.created_at.desc()))
    words = query.lower().split()
    if words:
        stmt = stmt.where(and_(*(word_matches(w) for w in words)))
    today = clock.today()
    return [product_info(p, today) for p in db.scalars(stmt.limit(MAX_RESULTS)).all()]


@mcp.tool(annotations=READ_ONLY)
def search_products(ctx: Context, query: str = "",
                    status: Literal["active", "archive", "replaced", "all"] = "active") -> list[ProductInfo]:
    """Find the user's products, with their covers (warranty, insurance, AMC...).

    Every word must appear somewhere in the product (name, brand, model, store) or
    its covers (type, name, provider, policy number), e.g. "car insurance",
    "LG washing", "Croma", "AMC". Empty lists everything.

    Args:
        query: Words to look for. Empty lists everything.
        status: active (in use, covered), archive (every cover ended), replaced, or all.
    """
    user_id = user_id_from(ctx)
    with SessionLocal() as db:
        return find_products(db, user_id, query, status)


@mcp.tool(annotations=READ_ONLY)
def get_product(ctx: Context, product_id: str) -> ProductInfo:
    """One product with all its covers, by the id from search_products."""
    user_id = user_id_from(ctx)
    try:
        pid = uuid.UUID(product_id)
    except ValueError:
        raise ToolError("product_id must be an id from search_products.") from None
    with SessionLocal() as db:
        product = db.scalar(select(Product).where(Product.id == pid, Product.user_id == user_id)
                            .options(selectinload(Product.covers)))
        if product is None:                       # also when it's someone else's
            raise ToolError("No product with that id.")
        return product_info(product, clock.today())


def find_expiries(db: Session, user_id: uuid.UUID, days: int) -> list[Expiry]:
    """Covers ending between today and `days` from now, soonest first."""
    today = clock.today()
    rows = db.execute(
        select(Cover, Product).join(Product, Cover.product_id == Product.id)
        .where(Cover.user_id == user_id, Product.status != ProductStatus.replaced,
               Cover.end_date >= today, Cover.end_date <= today + timedelta(days=days))
        .order_by(Cover.end_date).limit(MAX_RESULTS)).all()
    return [Expiry(product_id=str(p.id), product_name=p.name,
                   cover=f"{c.name} {COVER_NAMES[c.kind.value].lower()}" if c.name else COVER_NAMES[c.kind.value],
                   end_date=c.end_date, days_left=(c.end_date - today).days) for c, p in rows]


@mcp.tool(annotations=READ_ONLY)
def upcoming_expiries(ctx: Context, days: int = 30) -> list[Expiry]:
    """Warranties, guarantees, insurance and AMCs ending in the next `days` days, soonest first.

    Args:
        days: How far ahead to look, 1 to 365.
    """
    if not 1 <= days <= 365:
        raise ToolError("days must be between 1 and 365.")
    user_id = user_id_from(ctx)
    with SessionLocal() as db:
        return find_expiries(db, user_id, days)


@mcp.tool(annotations=READ_ONLY)
def list_reminders(ctx: Context) -> list[Reminder]:
    """Unread reminders from the app's bell (e.g. "Car insurance ends on 24 Dec")."""
    user_id = user_id_from(ctx)
    with SessionLocal() as db:
        rows = db.scalars(
            select(Notification).where(Notification.user_id == user_id,
                                       Notification.dismissed_at.is_(None),
                                       Notification.is_read.is_(False))
            .options(selectinload(Notification.product))
            .order_by(Notification.due_date).limit(MAX_RESULTS)).all()
        return [Reminder(message=n.message, due_date=n.due_date, product_name=n.product.name)
                for n in rows]


@mcp.tool(annotations=READ_ONLY)
def ask_my_bills(ctx: Context, question: str) -> Answer:
    """Answer a question from the user's own bills and warranty cards, with sources.

    Use it for things only the documents say, e.g. "Is the washing machine motor
    covered?" or "What does the AC's AMC include?".

    Args:
        question: The question, in plain words.
    """
    if len(question.strip()) < 3:
        raise ToolError("Ask a question of at least 3 characters.")
    user_id = user_id_from(ctx)
    with SessionLocal() as db:
        try:
            result = rag.ask(db, user_id, question.strip()[:500])
        except LLMError as exc:
            raise ToolError(str(exc)) from None
        return Answer(answer=result.answer, found=result.found, sources=[
            AnswerSource(id=s.id, product_name=s.product_name, filename=s.filename)
            for s in result.sources])


# ---------- HTTP: token check in front of the MCP app ----------

def _lookup(token: str) -> uuid.UUID | None:
    """Token -> user id (database call; run in a worker thread)."""
    with SessionLocal() as db:
        return user_for_token(db, token)


class TokenAuth:
    """ASGI wrapper: 401 unless `Authorization: Bearer <token>` is a valid token.

    On success it puts the user id in the request scope, where the tools read it.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Check the token, then hand the request to the MCP app."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        header = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
        scheme, _, token = header.partition(" ")
        user_id = None
        if scheme.lower() == "bearer" and token.strip():
            user_id = await anyio.to_thread.run_sync(_lookup, token.strip())
        if user_id is None:
            await send({"type": "http.response.start", "status": 401, "headers": [
                (b"content-type", b"application/json"),
                (b"www-authenticate", b'Bearer realm="memoory"'),
            ]})
            await send({"type": "http.response.body",
                        "body": b'{"detail":"Send a Memoory access token: Authorization: Bearer mem_..."}'})
            return
        scope[USER_KEY] = user_id
        await self.app(scope, receive, send)


def _new_session_manager() -> None:
    """(Re)build the MCP HTTP handler. The SDK's session manager can only be
    started once, so each app start (and each test) gets a fresh one.

    Stateless + JSON: every request stands alone (no server-side session to keep),
    so it works behind nginx and with more than one backend pod.
    DNS-rebinding protection is off: it guards servers on localhost without auth;
    here every request needs a token, which a rebinding web page can't supply.
    """
    mcp.streamable_http_app(
        streamable_http_path="/mcp", stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


async def _handle(scope: Scope, receive: Receive, send: Send) -> None:
    """Pass the request to the current session manager."""
    await mcp.session_manager.handle_request(scope, receive, send)


mcp_asgi = TokenAuth(_handle)


@asynccontextmanager
async def mcp_running() -> AsyncIterator[None]:
    """Start the MCP session manager (call from the API's lifespan)."""
    _new_session_manager()
    async with mcp.session_manager.run():
        yield
