"""Pure rule tests: no database needed."""
from datetime import date
from decimal import Decimal

from app.models import CoverKind, Product, ProductStatus
from app.products import add_years, apply_fields, find_missing, refresh_derived

TODAY = date(2026, 12, 13)


def make(**kw) -> Product:
    """A product built the way the API builds it (shortcuts become covers)."""
    p = Product(name="Fridge", status=ProductStatus.active)
    apply_fields(p, kw)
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
    assert p.missing_fields == ["purchase_date", "cost", "cover"]
    assert p.status == ProductStatus.active  # unknown dates -> not expired


def test_guarantee_alone_counts_as_cover():
    p = make(guarantee_years=Decimal(1))
    refresh_derived(p, TODAY)
    assert "cover" not in p.missing_fields


def test_zero_warranty_means_no_cover_but_not_missing():
    p = make(warranty_years=Decimal(0))
    refresh_derived(p, TODAY)
    assert "cover" not in p.missing_fields


# ---------- covers ----------

def test_shortcuts_become_main_covers_and_can_be_changed_or_removed():
    p = make(purchase_date=date(2026, 1, 10), warranty_years=Decimal(1))
    apply_fields(p, {"warranty_years": Decimal(2), "guarantee_years": Decimal("0.5")})
    refresh_derived(p, TODAY)
    assert [(c.kind, c.years) for c in p.covers] == [
        (CoverKind.warranty, Decimal(2)), (CoverKind.guarantee, Decimal("0.5"))]
    assert p.warranty_end_date == date(2028, 1, 10)
    assert p.guarantee_end_date == date(2026, 7, 10)

    apply_fields(p, {"guarantee_years": None})     # PATCH with null removes it
    assert [c.kind for c in p.covers] == [CoverKind.warranty]


def test_part_cover_keeps_the_product_active_after_the_warranty():
    p = make(purchase_date=date(2025, 3, 15), warranty_years=Decimal(1),
             covers=[{"kind": CoverKind.part, "name": "Compressor", "years": Decimal(10)}])
    refresh_derived(p, TODAY)
    assert p.warranty_end_date == date(2026, 3, 15)            # main warranty over
    assert p.covers[1].end_date == date(2035, 3, 15)           # compressor still covered
    assert p.status == ProductStatus.active


def test_insurance_uses_exact_dates_and_renewals_keep_history():
    old = {"kind": CoverKind.insurance, "start_date": date(2025, 1, 1),
           "end_date": date(2025, 12, 31), "provider": "Insurer"}
    p = make(purchase_date=date(2023, 1, 1), warranty_years=Decimal(2), covers=[old])
    refresh_derived(p, TODAY)
    assert p.status == ProductStatus.warranty_expired          # warranty and policy ended

    apply_fields(p, {"covers": [{**old, "start_date": date(2026, 1, 1),
                                  "end_date": date(2026, 12, 31)}]})
    refresh_derived(p, TODAY)
    assert p.status == ProductStatus.active                    # renewed
    assert len([c for c in p.covers if c.kind == CoverKind.insurance]) == 2


def test_cover_start_follows_the_purchase_date():
    p = make(purchase_date=date(2026, 1, 1), warranty_years=Decimal(1))
    refresh_derived(p, TODAY)
    apply_fields(p, {"purchase_date": date(2026, 6, 1)})
    refresh_derived(p, TODAY)
    assert p.warranty_end_date == date(2027, 6, 1)


def test_insurance_alone_counts_as_cover_on_a_bill():
    fields = {"name": "Car", "purchase_date": "2026-01-01", "store": "X", "cost": "1",
              "covers": [{"kind": "insurance", "end_date": "2027-01-01"}]}
    assert find_missing(fields) == []
