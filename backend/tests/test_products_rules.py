"""Pure rule tests: no database needed."""
from datetime import date
from decimal import Decimal

from app.models import Product, ProductStatus
from app.products import add_years, refresh_derived

TODAY = date(2026, 12, 13)


def make(**kw) -> Product:
    p = Product(name="Fridge", status=ProductStatus.active, **kw)
    return p


def test_add_years_handles_half_years_and_month_end():
    assert add_years(date(2024, 1, 31), Decimal("1.5")) == date(2025, 7, 31)
    assert add_years(date(2024, 2, 29), Decimal("1")) == date(2025, 2, 28)
    assert add_years(date(2024, 1, 1), None) is None


def test_active_while_any_cover_valid():
    p = make(purchase_date=date(2023, 1, 1), store="X", cost=Decimal(1),
             warranty_years=Decimal(1), guarantee_years=Decimal(5))
    refresh_derived(p, TODAY)
    assert p.warranty_end_date == date(2024, 1, 1)
    assert p.status == ProductStatus.active  # guarantee still valid


def test_expired_when_all_covers_past():
    p = make(purchase_date=date(2020, 1, 1), warranty_years=Decimal(2))
    refresh_derived(p, TODAY)
    assert p.status == ProductStatus.warranty_expired


def test_lifespan_exceeded_flag_even_when_expired():
    p = make(purchase_date=date(2018, 1, 1), warranty_years=Decimal(1),
             lifespan_years=Decimal(5))
    refresh_derived(p, TODAY)
    assert p.status == ProductStatus.warranty_expired
    assert p.lifespan_exceeded is True


def test_replaced_is_never_undone():
    p = make(purchase_date=date(2026, 1, 1), warranty_years=Decimal(5))
    p.status = ProductStatus.replaced
    refresh_derived(p, TODAY)
    assert p.status == ProductStatus.replaced


def test_missing_fields_listed():
    p = make(store="Croma")
    refresh_derived(p, TODAY)
    assert p.missing_fields == ["purchase_date", "cost", "warranty_years"]
    assert p.status == ProductStatus.active  # unknown dates -> not expired


def test_guarantee_alone_counts_as_cover():
    p = make(guarantee_years=Decimal(1))
    refresh_derived(p, TODAY)
    assert "warranty_years" not in p.missing_fields


def test_zero_warranty_means_no_cover_but_not_missing():
    p = make(warranty_years=Decimal(0))
    refresh_derived(p, TODAY)
    assert "warranty_years" not in p.missing_fields
