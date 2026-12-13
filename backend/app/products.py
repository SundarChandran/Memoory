"""Product rules: end dates, status, and flags. Pure functions, easy to test.

The worker (later PR) runs `refresh_derived` daily so status changes even
when nobody edits the product.
"""
import calendar
from datetime import UTC, date, datetime
from decimal import Decimal

from app.models import LifespanSource, Product, ProductStatus

# Details the LLM asks the user for when the bill doesn't have them.
REQUIRED_FIELDS = ("purchase_date", "store", "cost", "warranty_years")


def add_years(start: date, years: Decimal | None) -> date | None:
    """purchase_date + 1.5 years -> same day 18 months later (clamped to month end)."""
    if years is None:
        return None
    months = round(Decimal(years) * 12)
    total = start.month - 1 + months
    year, month = start.year + total // 12, total % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def refresh_derived(product: Product, today: date | None = None) -> None:
    """Recompute end dates, status and flags from the stored fields."""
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

    p.missing_fields = [f for f in REQUIRED_FIELDS if getattr(p, f) is None]

    # "Replaced" is the user's decision; never undo it automatically.
    if p.status == ProductStatus.replaced:
        return
    ends = [d for d in (p.warranty_end_date, p.guarantee_end_date) if d]
    expired = bool(ends) and max(ends) < today  # active while either cover is valid
    p.status = ProductStatus.warranty_expired if expired else ProductStatus.active


def apply_fields(product: Product, fields: dict) -> None:
    """Copy user-sent fields onto the product. A user-set lifespan wins over the LLM's."""
    for key, value in fields.items():
        setattr(product, key, value)
    if "lifespan_years" in fields:
        product.lifespan_source = LifespanSource.user if fields["lifespan_years"] else None
