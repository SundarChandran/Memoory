"""Product rules: end dates, status, and flags. Pure functions, easy to test.

The worker (later PR) runs `refresh_derived` daily so status changes even
when nobody edits the product.
"""
import calendar
from datetime import UTC, date, datetime
from decimal import Decimal

from app.models import LifespanSource, Product, ProductStatus

# Details the LLM asks the user for when the bill doesn't have them.
# "warranty_years" here means *cover*: Indian products come with a warranty,
# a guarantee, or both, so it counts as missing only when both are empty.
REQUIRED_FIELDS = ("purchase_date", "store", "cost", "warranty_years")
COVER_FIELDS = ("warranty_years", "guarantee_years")


def find_missing(values: dict) -> list[str]:
    """List which REQUIRED_FIELDS have no value.

    Cover rule: "warranty_years" is missing only if neither warranty nor
    guarantee is known. A product with just a guarantee is complete.
    (0 is a valid answer: "no warranty".)

    Args:
        values: Field name -> value. Absent keys and None count as empty.

    Returns:
        Missing field names, in REQUIRED_FIELDS order.
    """
    def empty(name: str) -> bool:
        return values.get(name) is None

    return [
        name for name in REQUIRED_FIELDS
        if (all(empty(c) for c in COVER_FIELDS) if name == "warranty_years" else empty(name))
    ]


def add_years(start: date, years: Decimal | None) -> date | None:
    """Add a number of years (decimals allowed) to a date.

    1.5 years = 18 months. If the day doesn't exist in the target month,
    it is clamped to the month's last day (Jan 31 + 1 month = Feb 28/29).

    Args:
        start: The start date, usually the purchase date.
        years: Years to add, or None.

    Returns:
        The new date, or None if `years` is None.
    """
    if years is None:
        return None
    months = round(Decimal(years) * 12)
    total = start.month - 1 + months
    year, month = start.year + total // 12, total % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def refresh_derived(product: Product, today: date | None = None) -> None:
    """Recompute a product's end dates, status and flags in place.

    Rules (see docs/decisions.md):
    - Warranty/guarantee end = purchase date + years.
    - `active` while either cover is valid; `warranty_expired` when both
      have ended; unknown dates stay `active`.
    - `replaced` is the user's choice and is never changed here.
    - `lifespan_exceeded` = past purchase date + lifespan years.
    - `missing_fields` = which REQUIRED_FIELDS are empty (warranty OR
      guarantee is enough for cover, see `find_missing`).

    Args:
        product: The product to update (not saved; the caller commits).
        today: Override for tests. Defaults to today's UTC date.
    """
    today = today or datetime.now(UTC).date()
    p = product

    if p.purchase_date:
        p.warranty_end_date = add_years(p.purchase_date, p.warranty_years)
        p.guarantee_end_date = add_years(p.purchase_date, p.guarantee_years)
        lifespan_end = add_years(p.purchase_date, p.lifespan_years)
    else:
        p.warranty_end_date = p.guarantee_end_date = lifespan_end = None

    # Danger flag: independent of status, still shown in Archive.
    p.lifespan_exceeded = bool(lifespan_end and lifespan_end < today)

    p.missing_fields = find_missing(
        {name: getattr(p, name) for name in (*REQUIRED_FIELDS, *COVER_FIELDS)})

    # "Replaced" is the user's decision; never undo it automatically.
    if p.status == ProductStatus.replaced:
        return
    ends = [d for d in (p.warranty_end_date, p.guarantee_end_date) if d]
    expired = bool(ends) and max(ends) < today  # active while either cover is valid
    p.status = ProductStatus.warranty_expired if expired else ProductStatus.active


def apply_fields(product: Product, fields: dict) -> None:
    """Copy validated request fields onto a product.

    If the user sets `lifespan_years`, `lifespan_source` becomes `user`, so
    the LLM won't overwrite it later.

    Args:
        product: The product to change.
        fields: Field name -> new value, from the request body.
    """
    for key, value in fields.items():
        setattr(product, key, value)
    if "lifespan_years" in fields:
        product.lifespan_source = LifespanSource.user if fields["lifespan_years"] else None
