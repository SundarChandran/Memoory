"""MCP server and personal access tokens.

The MCP tests connect with the official MCP client (the same library AI tools
use) to the real app in-process, so they prove a real client can connect,
list the tools and call them, and that each token only sees its owner's data.
"""
from datetime import date, timedelta
from unittest.mock import patch

import anyio
import httpx2
import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app import clock
from app.db import SessionLocal
from app.main import app
from app.mcp_server import mcp_running
from app.models import ApiToken, Cover, CoverKind, Notification, Product, ProductStatus
from app.rag import AskResult, Source
from app.tokens import MAX_TOKENS_PER_USER, hash_token


def user_id_of(client) -> str:
    """The logged-in test user's id (from /auth/me)."""
    return client.get("/auth/me").json()["id"]


def new_token(client, name: str = "Claude Desktop") -> str:
    """Create a token through the API and return it."""
    response = client.post("/tokens", json={"name": name})
    assert response.status_code == 201
    return response.json()["token"]


def add_product(user_id: str, name: str, *, store: str | None = None, ends_in: int | None = None,
                status: ProductStatus = ProductStatus.active) -> Product:
    """Save a product (optionally with a warranty ending in `ends_in` days)."""
    with SessionLocal() as db:
        product = Product(user_id=user_id, name=name, brand=name.split()[0], store=store,
                          purchase_date=date(2026, 1, 10), status=status, missing_fields=[])
        db.add(product)
        db.flush()
        if ends_in is not None:
            db.add(Cover(user_id=user_id, product_id=product.id, kind=CoverKind.warranty,
                         end_date=clock.today() + timedelta(days=ends_in)))
        db.commit()
        return product


def call_mcp(token: str, work):
    """Connect to /mcp as an MCP client with `token`, run `work(session)`, return its result."""
    async def run():
        async with mcp_running():
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport, base_url="http://testserver",
                                          headers={"Authorization": f"Bearer {token}"}) as http, \
                    streamable_http_client("http://testserver/mcp", http_client=http) as (read, write), \
                    ClientSession(read, write) as session:
                await session.initialize()
                return await work(session)
    return anyio.run(run)


def tool(token: str, name: str, arguments: dict | None = None):
    """Call one tool; returns (is_error, structured result or error text)."""
    async def work(session):
        result = await session.call_tool(name, arguments or {})
        if result.is_error:
            return True, result.content[0].text
        return False, result.structured_content["result"] if "result" in result.structured_content \
            else result.structured_content
    return call_mcp(token, work)


# ---------- Tokens API ----------

def test_token_is_shown_once_and_stored_only_as_a_hash(make_user):
    client = make_user()
    token = new_token(client)
    assert token.startswith("mem_") and len(token) > 40

    listed = client.get("/tokens").json()
    assert [t["name"] for t in listed] == ["Claude Desktop"]
    assert "token" not in listed[0] and token.startswith(listed[0]["prefix"])
    with SessionLocal() as db:
        row = db.get(ApiToken, listed[0]["id"])
        assert row.token_hash == hash_token(token) and token not in row.token_hash


def test_revoke_and_ownership(make_user):
    alice, bob = make_user(), make_user()
    new_token(alice)
    token_id = alice.get("/tokens").json()[0]["id"]
    assert bob.delete(f"/tokens/{token_id}").status_code == 404      # not Bob's to revoke
    assert alice.delete(f"/tokens/{token_id}").status_code == 204
    assert alice.get("/tokens").json() == []


def test_token_limit(make_user):
    client = make_user()
    for i in range(MAX_TOKENS_PER_USER):
        new_token(client, f"t{i}")
    response = client.post("/tokens", json={"name": "one more"})
    assert response.status_code == 409


def test_tokens_need_login(needs_db):
    from fastapi.testclient import TestClient
    assert TestClient(app).get("/tokens").status_code == 401


# ---------- MCP: authentication ----------

@pytest.mark.parametrize("header", [None, "Bearer ", "Bearer mem_not-a-real-token", "Basic abc"])
def test_mcp_needs_a_valid_token(needs_db, header):
    from fastapi.testclient import TestClient
    headers = {"Authorization": header} if header else {}
    response = TestClient(app).post("/mcp", headers=headers, json={})
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer")


def test_revoked_token_stops_working(make_user):
    client = make_user()
    token = new_token(client)
    assert tool(token, "list_reminders") == (False, [])
    client.delete(f"/tokens/{client.get('/tokens').json()[0]['id']}")

    from fastapi.testclient import TestClient
    assert TestClient(app).post("/mcp", headers={"Authorization": f"Bearer {token}"}, json={}).status_code == 401


def test_using_a_token_records_last_used(make_user):
    client = make_user()
    token = new_token(client)
    assert client.get("/tokens").json()[0]["last_used_at"] is None
    tool(token, "list_reminders")
    assert client.get("/tokens").json()[0]["last_used_at"] is not None


# ---------- MCP: tools ----------

def test_lists_the_read_only_tools(make_user):
    token = new_token(make_user())

    async def work(session):
        return (await session.list_tools()).tools
    tools = {t.name: t for t in call_mcp(token, work)}
    assert set(tools) == {"search_products", "get_product", "upcoming_expiries",
                          "list_reminders", "ask_my_bills"}
    assert all(t.annotations.read_only_hint for t in tools.values())


def test_search_sees_only_the_token_owners_products(make_user):
    alice, bob = make_user(), make_user()
    add_product(user_id_of(alice), "LG Washing Machine", store="Croma", ends_in=200)
    add_product(user_id_of(alice), "Old Nokia phone", status=ProductStatus.replaced)
    add_product(user_id_of(bob), "LG Television")

    error, found = tool(new_token(alice), "search_products", {"query": "lg"})
    assert not error and [p["name"] for p in found] == ["LG Washing Machine"]
    assert found[0]["covers"][0]["kind"] == "Warranty" and found[0]["store"] == "Croma"

    _, by_store = tool(new_token(alice, "2"), "search_products", {"query": "croma"})
    assert [p["name"] for p in by_store] == ["LG Washing Machine"]
    _, replaced = tool(new_token(alice, "3"), "search_products", {"status": "replaced"})
    assert [p["name"] for p in replaced] == ["Old Nokia phone"]


def test_get_product_refuses_someone_elses(make_user):
    alice, bob = make_user(), make_user()
    bobs = add_product(user_id_of(bob), "Bob's TV")
    mine = add_product(user_id_of(alice), "Alice's fridge")
    token = new_token(alice)

    assert tool(token, "get_product", {"product_id": str(mine.id)})[1]["name"] == "Alice's fridge"
    error, message = tool(token, "get_product", {"product_id": str(bobs.id)})
    assert error and message.endswith("No product with that id.")
    assert tool(token, "get_product", {"product_id": "nope"})[0] is True


def test_upcoming_expiries_soonest_first(make_user):
    client = make_user()
    uid = user_id_of(client)
    add_product(uid, "Car insurance", ends_in=40)
    add_product(uid, "AC AMC", ends_in=5)
    add_product(uid, "Fan", ends_in=-3)          # already ended: not upcoming
    token = new_token(client)

    _, soon = tool(token, "upcoming_expiries", {"days": 60})
    assert [(e["product_name"], e["days_left"]) for e in soon] == [("AC AMC", 5), ("Car insurance", 40)]
    assert tool(token, "upcoming_expiries", {"days": 0})[0] is True    # out of range


def test_reminders_are_the_unread_ones(make_user):
    client = make_user()
    uid = user_id_of(client)
    product = add_product(uid, "Swift VXi")
    with SessionLocal() as db:
        for key, read in (("a", False), ("b", True)):
            db.add(Notification(user_id=uid, product_id=product.id, rule="test", dedupe_key=key,
                                message=f"Reminder {key}", due_date=date(2027, 1, 1), is_read=read))
        db.commit()
    _, reminders = tool(new_token(client), "list_reminders")
    assert reminders == [{"message": "Reminder a", "due_date": "2027-01-01", "product_name": "Swift VXi"}]


def test_ask_my_bills_uses_the_owners_documents(make_user):
    client = make_user()
    uid = user_id_of(client)
    fake = AskResult("The motor is covered for 10 years [S1].", found=True, sources=[
        Source(id="S1", kind="document", text="Motor 10 years", product_id=None,
               product_name="LG washer", filename="bill.pdf")])
    with patch("app.mcp_server.rag.ask", return_value=fake) as ask:
        error, answer = tool(new_token(client), "ask_my_bills", {"question": "Is the motor covered?"})
    assert not error and answer["answer"].startswith("The motor is covered")
    assert answer["sources"] == [{"id": "S1", "product_name": "LG washer", "filename": "bill.pdf"}]
    assert str(ask.call_args.args[1]) == uid           # searched this user's documents only



def add_cover(product: Product, kind: CoverKind, **fields) -> None:
    """Add a cover (e.g. insurance with a provider) to a saved product."""
    with SessionLocal() as db:
        db.add(Cover(user_id=product.user_id, product_id=product.id, kind=kind,
                     end_date=date(2026, 12, 24), **fields))
        db.commit()


def test_search_matches_each_word_in_the_product_or_its_covers(make_user):
    client = make_user()
    uid = user_id_of(client)
    swift = add_product(uid, "Swift VXi")   # nothing about insurance in the product itself
    add_cover(swift, CoverKind.insurance, name="Comprehensive car insurance", provider="ICICI Lombard",
              policy_number="POL-3001")
    magnite = add_product(uid, "Nissan Magnite XL - Digit Private Car Policy")
    add_cover(magnite, CoverKind.insurance, provider="Go Digit")
    add_product(uid, "LG Washing Machine", store="Croma", ends_in=100)
    token = new_token(client)

    def names(query):
        _, found = tool(token, "search_products", {"query": query, "status": "all"})
        return sorted(p["name"] for p in found)

    both_cars = sorted(["Swift VXi", "Nissan Magnite XL - Digit Private Car Policy"])
    assert names("car insurance") == both_cars          # words can match different fields
    assert names("Insurance") == both_cars              # the cover type
    assert names("icici") == ["Swift VXi"]              # the provider
    assert names("pol-3001") == ["Swift VXi"]           # the policy number
    assert names("swift insurance") == ["Swift VXi"]    # every word must match
    assert names("washing croma") == ["LG Washing Machine"]
    assert names("warranty") == ["LG Washing Machine"]
    assert names("100%") == []                          # % is searched literally, not a wildcard
