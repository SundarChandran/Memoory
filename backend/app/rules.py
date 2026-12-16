"""Notification rules: a small YAML DSL, validated, then evaluated daily.

Why a DSL: rules like "remind me 7 days before insurance ends" change more
often than code. They live in rules/notifications.yaml and are checked
against a strict schema, so a typo fails loudly at load time instead of
silently never notifying. Conditions come from a fixed list (no `eval`), so
the file can't run arbitrary code.

Flow: load_rules() -> evaluate(rules, products, today) -> list of Alerts
      -> run() saves them as notifications (skipping ones already sent).
"""
import string
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models import Cover, CoverKind, Notification, Product, ProductStatus
from app.products import add_years, refresh_derived

PLACEHOLDERS = {"product", "cover", "end_date", "days_left", "provider"}
COVER_LABELS = {
    CoverKind.warranty: "warranty", CoverKind.guarantee: "guarantee",
    CoverKind.extended_warranty: "extended warranty", CoverKind.part: "part cover",
    CoverKind.insurance: "insurance", CoverKind.amc: "AMC",
}


# ---------- schema of the YAML file ----------

class _Strict(BaseModel):
    """Unknown keys are errors, so a misspelled condition is caught."""
    model_config = ConfigDict(extra="forbid")


class CoverWhen(_Strict):
    """Conditions for `target: cover` rules."""
    ends_within_days: int = Field(ge=0, le=365)
    kinds: list[CoverKind] | None = None   # only these cover kinds; all if missing


class ProductWhen(_Strict):
    """Conditions for `target: product` rules."""
    lifespan_exceeded: Literal[True]


class _RuleBase(_Strict):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    message: str = Field(min_length=1, max_length=300)
    notify: Literal["in_app"] = "in_app"   # email comes later

    @field_validator("message")
    @classmethod
    def known_placeholders(cls, message: str) -> str:
        """Only {product}, {cover}, ... are allowed in messages."""
        used = {field for _, field, _, _ in string.Formatter().parse(message) if field}
        unknown = used - PLACEHOLDERS
        if unknown:
            raise ValueError(f"Unknown placeholder(s): {', '.join(sorted(unknown))}")
        return message


class CoverRule(_RuleBase):
    """Checked for every cover, e.g. "insurance ends within 7 days"."""
    target: Literal["cover"]
    when: CoverWhen


class ProductRule(_RuleBase):
    """Checked for every product, e.g. "past its safe lifespan"."""
    target: Literal["product"]
    when: ProductWhen


class RuleSet(_Strict):
    """The whole rules file. `target` picks the rule type.

    (Not `on:` — YAML 1.1 reads a bare `on` key as the boolean true.)
    """
    rules: list[Annotated[CoverRule | ProductRule, Field(discriminator="target")]]

    @model_validator(mode="after")
    def unique_names(self) -> "RuleSet":
        """Rule names are part of the dedupe key, so they must be unique."""
        names = [rule.name for rule in self.rules]
        if len(names) != len(set(names)):
            raise ValueError("Rule names must be unique")
        return self


def load_rules(path: str | Path | None = None) -> RuleSet:
    """Read and validate the rules file.

    Raises:
        pydantic.ValidationError: The file doesn't match the schema.
    """
    path = Path(path or settings.rules_file)
    return RuleSet.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


# ---------- evaluation ----------

@dataclass
class Alert:
    """A notification a rule wants to send."""
    rule: str
    product: Product
    cover: Cover | None
    due_date: date
    message: str

    @property
    def dedupe_key(self) -> str:
        """Same rule + same cover/product + same due date = same alert."""
        subject = self.cover.id if self.cover else self.product.id
        return f"{self.rule}:{subject}:{self.due_date.isoformat()}"


def cover_label(cover: Cover) -> str:
    """ "Comprehensive car insurance", "Compressor part cover", "Warranty"."""
    label = COVER_LABELS[cover.kind]
    if not cover.name:
        return label.capitalize()
    return cover.name if label.split()[0] in cover.name.lower() else f"{cover.name} {label}"


def days_left_text(days: int) -> str:
    """0 -> "today", 1 -> "in 1 day", 9 -> "in 9 days"."""
    return "today" if days == 0 else f"in {days} day{'s' if days != 1 else ''}"


def render(template: str, **values: str) -> str:
    """Fill a message template. Placeholders were checked when the rules loaded."""
    return template.format_map({key: values.get(key, "") for key in PLACEHOLDERS})


def evaluate(rules: RuleSet, products: list[Product], today: date) -> list[Alert]:
    """Check every rule against every (not replaced) product and its covers.

    Pure function: no database, easy to test with any `today`.
    """
    alerts = []
    for product in products:
        if product.status == ProductStatus.replaced:
            continue
        for rule in rules.rules:
            if isinstance(rule, CoverRule):
                for cover in product.covers:
                    if cover.end_date is None:
                        continue
                    if rule.when.kinds and cover.kind not in rule.when.kinds:
                        continue
                    days = (cover.end_date - today).days
                    if 0 <= days <= rule.when.ends_within_days:
                        alerts.append(Alert(rule.name, product, cover, cover.end_date, render(
                            rule.message, product=product.name, cover=cover_label(cover),
                            end_date=f"{cover.end_date:%d %b %Y}", days_left=days_left_text(days),
                            provider=cover.provider or "")))
            elif product.lifespan_exceeded and product.purchase_date and product.lifespan_years:
                due = add_years(product.purchase_date, product.lifespan_years)
                alerts.append(Alert(rule.name, product, None, due,
                                    render(rule.message, product=product.name)))
    return alerts


@dataclass
class RunStats:
    """What one worker run did."""
    products: int
    alerts: int     # alerts the rules produced today
    created: int    # new notifications (the rest were already sent)


def run(db: Session, rules: RuleSet, today: date,
        user_ids: list[uuid.UUID] | None = None) -> RunStats:
    """The daily job: refresh every product, then save new notifications.

    1. `refresh_derived` for each product, so statuses move on their own
       (e.g. to Archive the day after the last cover ends).
    2. Evaluate the rules.
    3. Insert notifications with ON CONFLICT DO NOTHING on (user, dedupe_key):
       already sent or dismissed -> skipped. Safe to run many times a day.

    Args:
        user_ids: Only these users (tests). Default: everyone.
    """
    query = select(Product).options(selectinload(Product.covers))
    if user_ids is not None:
        query = query.where(Product.user_id.in_(user_ids))
    products = db.scalars(query).all()
    for product in products:
        refresh_derived(product, today)
    db.flush()

    alerts = evaluate(rules, list(products), today)
    created = 0
    for alert in alerts:
        result = db.execute(insert(Notification).values(
            user_id=alert.product.user_id, product_id=alert.product.id,
            cover_id=alert.cover.id if alert.cover else None, rule=alert.rule,
            dedupe_key=alert.dedupe_key, message=alert.message, due_date=alert.due_date,
        ).on_conflict_do_nothing(constraint="uq_notifications_user_key")
            .returning(Notification.id))
        # RETURNING gives a row only when it was inserted (rowcount isn't reliable here).
        created += len(result.all())
    db.commit()
    return RunStats(products=len(products), alerts=len(alerts), created=created)
