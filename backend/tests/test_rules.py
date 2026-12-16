"""Notification rules (YAML DSL), the daily run, the worker schedule and the API."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import CoverKind, Notification, Product, ProductStatus, User
from app.products import apply_fields, refresh_derived
from app.rules import RuleSet, evaluate, load_rules, run
from app.worker import seconds_until_next_run

TODAY = date(2026, 12, 16)


def product(name, user_id=None, **fields) -> Product:
    p = Product(user_id=user_id, name=name, status=ProductStatus.active)
    apply_fields(p, fields)
    refresh_derived(p, TODAY)
    return p


def sample_products(user_id=None) -> list[Product]:
    insurance = lambda start, end: {"kind": CoverKind.insurance,  # noqa: E731
                                    "name": "Comprehensive car insurance",
                                    "start_date": start, "end_date": end, "provider": "ICICI Lombard"}
    return [
        product("Swift VXi", user_id, purchase_date=date(2023, 12, 12), warranty_years=Decimal(2),
                covers=[insurance(date(2024, 12, 25), date(2025, 12, 24)),      # history
                        insurance(date(2025, 12, 25), date(2026, 12, 24))]),    # 8 days left
        product("Godrej Fridge", user_id, purchase_date=date(2026, 1, 10), warranty_years=Decimal(1),
                covers=[{"kind": CoverKind.part, "name": "Compressor", "years": Decimal(10)}]),
        product("Air Cooler", user_id, purchase_date=date(2017, 4, 2), warranty_years=Decimal(1),
                lifespan_years=Decimal(8)),
        product("Old Phone", user_id, purchase_date=date(2026, 1, 1), warranty_years=Decimal(1)),
    ]


# ---------- the rules file ----------

def test_the_shipped_rules_file_is_valid():
    assert [r.name for r in load_rules().rules] == [
        "cover_ending", "insurance_renew_now", "lifespan_exceeded"]


@pytest.mark.parametrize(("rule", "error"), [
    ({"name": "x", "target": "cover", "when": {"ends_within_days": 30, "typo": 1}, "message": "m"},
     "Extra inputs"),
    ({"name": "x", "target": "cover", "when": {"ends_within_days": 30}, "message": "{price}"},
     "Unknown placeholder"),
    ({"name": "x", "target": "cover", "when": {"ends_within_days": 30, "kinds": ["boat"]},
      "message": "m"}, "kinds"),
    ({"name": "x", "target": "cover", "when": {"ends_within_days": 999}, "message": "m"},
     "less than or equal"),
    ({"name": "x", True: "cover", "when": {"ends_within_days": 1}, "message": "m"},   # `on:` in YAML
     "discriminator"),
])
def test_bad_rules_fail_loudly(rule, error):
    with pytest.raises(ValidationError, match=error):
        RuleSet.model_validate({"rules": [rule]})


def test_rule_names_must_be_unique():
    rule = {"name": "x", "target": "product", "when": {"lifespan_exceeded": True}, "message": "m"}
    with pytest.raises(ValidationError, match="unique"):
        RuleSet.model_validate({"rules": [rule, rule]})


# ---------- evaluation (no database) ----------

def test_evaluate_finds_ending_covers_and_lifespan():
    products = sample_products()
    products[3].status = ProductStatus.replaced            # replaced: never notified
    alerts = {(a.rule, a.product.name, a.message) for a in evaluate(load_rules(), products, TODAY)}
    assert alerts == {
        ("cover_ending", "Swift VXi",
         "Comprehensive car insurance for Swift VXi ends on 24 Dec 2026 (in 8 days)."),
        ("cover_ending", "Godrej Fridge", "Warranty for Godrej Fridge ends on 10 Jan 2027 (in 25 days)."),
        ("lifespan_exceeded", "Air Cooler",
         "Air Cooler is past its expected safe lifespan. Check it or plan a replacement."),
    }


def test_insurance_gets_a_second_reminder_inside_7_days():
    car = sample_products()[0]
    rules = [a.rule for a in evaluate(load_rules(), [car], date(2026, 12, 18))]   # 6 days left
    assert rules == ["cover_ending", "insurance_renew_now"]


def test_window_edges_today_and_day_31():
    p = product("TV", purchase_date=date(2025, 12, 16), warranty_years=Decimal(1))   # ends today
    assert [a.message for a in evaluate(load_rules(), [p], TODAY)] == [
        "Warranty for TV ends on 16 Dec 2026 (today)."]
    assert evaluate(load_rules(), [p], date(2026, 11, 15)) == []                     # 31 days before


# ---------- the daily run (database) ----------

@pytest.fixture
def owner(needs_db):
    with SessionLocal() as db:
        user = User(google_sub=f"rules-{uuid.uuid4()}", email=f"rules-{uuid.uuid4()}@example.com")
        db.add(user)
        db.flush()
        db.add_all(sample_products(user.id))
        db.commit()
        yield user.id
    with SessionLocal() as db:
        db.delete(db.get(User, user.id))
        db.commit()


def count(db, user_id, **where):
    query = select(func.count()).select_from(Notification).where(Notification.user_id == user_id)
    for key, value in where.items():
        query = query.where(getattr(Notification, key) == value)
    return db.scalar(query)


def test_run_creates_each_alert_once_and_respects_dismiss(owner):
    rules = load_rules()
    with SessionLocal() as db:
        stats = run(db, rules, TODAY, [owner])
        assert stats.created == 4 and count(db, owner) == 4   # car, fridge, phone + cooler lifespan
        assert run(db, rules, TODAY, [owner]).created == 0   # same day again: nothing new
        assert count(db, owner) == 4
        run(db, rules, date(2026, 12, 18), [owner])   # 6 days left: only the "renew now" reminder is new
        assert count(db, owner) == 5 and count(db, owner, rule="insurance_renew_now") == 1

        note = db.scalars(select(Notification).where(Notification.user_id == owner,
                                                     Notification.rule == "lifespan_exceeded")).one()
        note.dismissed_at = datetime.now(ZoneInfo("UTC"))
        db.commit()
        run(db, rules, date(2026, 12, 17), [owner])   # next day: dismissed one is not recreated
        assert count(db, owner, rule="lifespan_exceeded") == 1


def test_run_moves_products_to_archive_when_the_last_cover_ends(owner):
    with SessionLocal() as db:
        run(db, load_rules(), date(2027, 2, 1), [owner])   # phone's 1-year warranty ended on 1 Jan 2027
        phone = db.scalars(select(Product).where(Product.user_id == owner,
                                                 Product.name == "Old Phone")).one()
        assert phone.status == ProductStatus.warranty_expired


# ---------- API ----------

def test_notifications_api(owner, make_user):
    from fastapi.testclient import TestClient

    from app import auth
    from app.main import app
    with SessionLocal() as db:
        run(db, load_rules(), TODAY, [owner])
    client = TestClient(app)
    client.cookies.set(auth.COOKIE_NAME, auth.create_session_token(owner))

    items = client.get("/notifications").json()
    assert len(items) == 4 and not any(n["is_read"] for n in items)
    assert {n["product_name"] for n in items} >= {"Swift VXi", "Godrej Fridge"}

    first = items[0]["id"]
    assert client.post(f"/notifications/{first}/read").status_code == 204
    assert client.get("/notifications").json()[-1]["id"] == first     # read ones go last

    assert make_user().post(f"/notifications/{first}/dismiss").status_code == 404  # not theirs
    assert client.post(f"/notifications/{first}/dismiss").status_code == 204
    assert len(client.get("/notifications").json()) == 3

    assert client.post("/notifications/read-all").status_code == 204
    assert all(n["is_read"] for n in client.get("/notifications").json())
    assert TestClient(app).get("/notifications").status_code == 401


# ---------- worker schedule ----------

def test_next_run_is_today_or_tomorrow_at_the_hour():
    ist = ZoneInfo("Asia/Kolkata")
    assert seconds_until_next_run(datetime(2026, 12, 16, 7, 30, tzinfo=ist), 8) == 30 * 60
    assert seconds_until_next_run(datetime(2026, 12, 16, 8, 0, tzinfo=ist), 8) == 24 * 3600
    assert seconds_until_next_run(datetime(2026, 12, 16, 20, 0, tzinfo=ist), 8) == 12 * 3600
