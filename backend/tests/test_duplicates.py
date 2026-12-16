"""Rules for "is this the same item?" (no database needed)."""
from app.duplicates import normalize, same_item
from app.models import Product


def saved(**kw) -> Product:
    return Product(name=kw.pop("name", "LG Front Load Washer 8kg"), **kw)


def test_normalize_ignores_case_spaces_and_dashes():
    assert normalize(" INV-1042 ") == normalize("inv 1042") == "inv1042"


def test_names_that_differ_slightly_match():
    assert same_item({"name": "LG Front Load Washer 8 kg"}, saved())
    assert same_item({"name": "LG Front Load Washer"}, saved())   # one contains the other


def test_different_names_do_not_match():
    assert not same_item({"name": "Samsung Refrigerator"}, saved())


def test_different_brands_never_match():
    assert not same_item({"name": "LG Front Load Washer 8kg", "brand": "Bosch"}, saved(brand="LG"))


def test_model_numbers_decide_when_both_are_known():
    assert same_item({"name": "Washer", "model": "FHM1408BDL"}, saved(model="fhm-1408bdl"))
    assert not same_item({"name": "LG Front Load Washer 8kg", "model": "FHM1207"},
                         saved(model="FHM1408BDL"))
