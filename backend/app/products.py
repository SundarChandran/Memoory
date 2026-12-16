"""Product rules: end dates, status, and flags. Pure functions, easy to test.

The worker (later PR) runs `refresh_derived` daily so status changes even
when nobody edits the product.
"""
import calendar
from datetime import UTC, date, datetime
from decimal import Decimal

from app.models import Cover, CoverKind, LifespanSource, Product, ProductStatus

# Details the LLM asks the user for when the bill doesn't have them.
# "cover" = any warranty, guarantee, insurance, ... Indian products come with a
# warranty, a guarantee, or both, so one of them is enough.
REQUIRED_FIELDS = ("purchase_date", "store", "cost", "cover")

# Shortcut fields (form, LLM) -> the product's main cover of that kind.
SHORTCUTS = {"warranty_years": CoverKind.warranty, "guarantee_years": CoverKind.guarantee}


def has_cover_values(values: dict) -> bool:
    """True if field values (e.g. from a bill) include any cover."""
    return any(values.get(key) is not None for key in SHORTCUTS) or bool(values.get("covers"))


def find_missing(values: dict, has_cover: bool | None = None) -> list[str]:
    """List which REQUIRED_FIELDS have no value.

    Cover rule: "cover" is missing only if the product has no cover at all.
    A product with just a guarantee (or just insurance) is complete.
    (0 years is a valid answer: "no warranty".)

    Args:
        values: Field name -> value. Absent keys and None count as empty.
        has_cover: Whether a cover exists. Defaults to checking `values`
            (warranty_years, guarantee_years, covers).

    Returns:
        Missing field names, in REQUIRED_FIELDS order.
    """
    if has_cover is None:
        has_cover = has_cover_values(values)
    return [
        name for name in REQUIRED_FIELDS
        if (not has_cover if name == "cover" else values.get(name) is None)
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


def cover_end(cover: Cover, purchase_date: date | None) -> date | None:
    """When a cover ends.

    With `years`: start (or the purchase date) + years. Without: the end date
    that was entered (e.g. from an insurance policy).
    """
    if cover.years is None:
        return cover.end_date
    start = cover.start_date or purchase_date
    return add_years(start, cover.years) if start else None


def refresh_derived(product: Product, today: date | None = None) -> None:
    """Recompute a product's cover end dates, status and flags in place.

    Rules (see docs/decisions.md):
    - Each cover's end = start (default: purchase date) + years, or its
      entered end date.
    - `active` while ANY cover is still running; `warranty_expired` (the
      Archive page) when every cover has ended; unknown dates stay `active`.
      So a fridge whose 1-year warranty ended is still active while its
      10-year compressor cover runs, and a car stays active while insured.
    - `replaced` is the user's choice and is never changed here.
    - `lifespan_exceeded` = past purchase date + lifespan years.
    - `missing_fields` = which REQUIRED_FIELDS are empty.

    Args:
        product: The product to update (not saved; the caller commits).
        today: Override for tests. Defaults to today's UTC date.
    """
    today = today or datetime.now(UTC).date()
    p = product

    for cover in p.covers:
        cover.end_date = cover_end(cover, p.purchase_date)
    lifespan_end = add_years(p.purchase_date, p.lifespan_years) if p.purchase_date else None

    # Danger flag: independent of status, still shown in Archive.
    p.lifespan_exceeded = bool(lifespan_end and lifespan_end < today)

    p.missing_fields = find_missing(
        {name: getattr(p, name, None) for name in REQUIRED_FIELDS}, has_cover=bool(p.covers))

    # "Replaced" is the user's decision; never undo it automatically.
    if p.status == ProductStatus.replaced:
        return
    ends = [c.end_date for c in p.covers if c.end_date]
    expired = bool(ends) and max(ends) < today  # active while any cover runs
    p.status = ProductStatus.warranty_expired if expired else ProductStatus.active


def set_main_cover(product: Product, kind: CoverKind, years) -> None:
    """Create, change or remove the product's main warranty or guarantee.

    Args:
        product: The product.
        kind: CoverKind.warranty or CoverKind.guarantee.
        years: New length in years, or None to remove the cover.
    """
    cover = product.main_cover(kind)
    if years is None:
        if cover is not None:
            product.covers.remove(cover)  # delete-orphan deletes the row
    elif cover is not None:
        cover.years = years
    else:
        product.covers.append(Cover(user_id=product.user_id, kind=kind, years=years))


def apply_fields(product: Product, fields: dict) -> None:
    """Copy validated request fields onto a product.

    - `warranty_years` / `guarantee_years` set the main warranty/guarantee cover.
    - `covers` (a list) adds extra covers, e.g. a compressor or an insurance policy.
    - If the user sets `lifespan_years`, `lifespan_source` becomes `user`, so
      the LLM won't overwrite it later.

    Args:
        product: The product to change (its `user_id` must be set).
        fields: Field name -> new value, from the request body.
    """
    fields = dict(fields)
    shortcuts = {key: fields.pop(key) for key in SHORTCUTS if key in fields}
    new_covers = fields.pop("covers", None) or []
    for key, value in fields.items():
        setattr(product, key, value)
    if "lifespan_years" in fields:
        product.lifespan_source = LifespanSource.user if fields["lifespan_years"] else None
    for key, years in shortcuts.items():
        set_main_cover(product, SHORTCUTS[key], years)
    for cover in new_covers:
        product.covers.append(Cover(user_id=product.user_id, **cover))
