"""Tests for the catalog and promotion tools, against the real challenge data."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from emporio.data import is_available_for_purchase, load_store
from emporio.data.loader import CSV_FILES, POLICY_FILE
from emporio.tools.catalog import (
    get_product_details,
    list_active_promotions,
    list_categories,
    resolve_category,
    search_products,
)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
pytestmark = pytest.mark.skipif(
    not all((DATA_DIR / n).is_file() for n in [*CSV_FILES.values(), POLICY_FILE]),
    reason="challenge files not in data/ (see data/README.md)",
)


@pytest.fixture(scope="module")
def store():
    return load_store(DATA_DIR)


def test_every_tool_result_is_json_serializable(store) -> None:
    for result in [
        list_categories(store),
        search_products(store, category="violão", max_price=1000),
        get_product_details(store, product_id=96),
        list_active_promotions(store, campaign_query="Black Friday"),
    ]:
        json.dumps(result, ensure_ascii=False)


def test_takamine_gd20_price_and_stock(store) -> None:
    result = get_product_details(store, product_name="Takamine GD20")
    assert result["status"] == "ok"
    product = result["product"]
    assert product["name"] == "Takamine GD20 Dreadnought Natural"
    assert product["price_brl"] == 2199.0
    assert product["stock_quantity"] == 5
    assert product["available_for_purchase"] is True


def test_acoustic_guitars_up_to_1000(store) -> None:
    result = search_products(store, category="violão", max_price=1000, limit=20)
    ids = {p["product_id"] for p in result["results"]}
    assert result["category"] == "Violões"
    assert result["total_matches"] == 12
    assert 96 not in ids and 113 not in ids  # out of stock / discontinued
    assert all(p["price_brl"] <= 1000 for p in result["results"])
    prices = [p["price_brl"] for p in result["results"]]
    assert prices == sorted(prices)
    unavailable = {p["product_id"] for p in result["unavailable_matches"]}
    assert unavailable == {96, 113}


def test_category_word_inside_query(store) -> None:
    result = search_products(store, query="violão nylon", max_price=700)
    assert result["category"] == "Violões"
    assert result["results"]
    assert all("Nylon" in p["name"] for p in result["results"])


def test_search_is_accent_and_case_insensitive(store) -> None:
    with_accent = search_products(store, query="Aço", category="violoes")
    without = search_products(store, query="aco", category="VIOLÕES")
    assert with_accent["total_matches"] == without["total_matches"] > 0


@pytest.mark.parametrize("word", ["saxofone", "trompete", "violino"])
def test_empty_categories_are_in_scope(store, word) -> None:
    result = search_products(store, query=word)
    assert result["category_status"] == "empty_in_scope"
    assert result["results"] == []


def test_unknown_category(store) -> None:
    result = search_products(store, category="amplificadores")
    assert result["status"] == "unknown_category"
    assert "Violões" in result["known_categories"]


def test_list_categories_counts(store) -> None:
    categories = {c["category_id"]: c for c in list_categories(store)["categories"]}
    assert len(categories) == 9
    assert {cid for cid, c in categories.items() if c["total_products"] == 0} == {6, 7, 8}
    assert sum(c["total_products"] for c in categories.values()) == 65
    expected_available = sum(is_available_for_purchase(r) for _, r in store.products.iterrows())
    assert sum(c["available_products"] for c in categories.values()) == expected_available


@pytest.mark.parametrize(
    ("product_id", "status"),
    [(96, "active"), (136, "discontinued"), (130, "coming_soon")],
)
def test_unavailable_products_come_with_alternatives(store, product_id, status) -> None:
    product = get_product_details(store, product_id=product_id)["product"]
    assert product["status"] == status
    assert product["available_for_purchase"] is False
    alternatives = product["similar_available_products"]
    assert 1 <= len(alternatives) <= 3
    assert all(a["available_for_purchase"] for a in alternatives)
    assert all(a["category"] == product["category"] for a in alternatives)


def test_discontinued_with_stock_is_not_for_sale(store) -> None:
    product = get_product_details(store, product_id=136)["product"]
    assert product["stock_quantity"] == 13
    assert "no longer sold" in product["status_detail"]


def test_record_conflict_is_flagged(store) -> None:
    product = get_product_details(store, product_id=137)["product"]
    assert product["record_conflict"] is True
    assert "record_conflict_warning" in product
    consistent = get_product_details(store, product_id=138)["product"]
    assert "record_conflict_warning" not in consistent


def test_conflicting_description_is_not_searchable(store) -> None:
    # 137 is named Yamaha but its description says Ibanez: an "ibanez" search must not return it.
    result = search_products(store, query="ibanez", only_available=False)
    assert 137 not in {p["product_id"] for p in result["results"]}


def test_ambiguous_name_returns_candidates(store) -> None:
    result = get_product_details(store, product_name="Yamaha")
    assert result["status"] == "ambiguous"
    assert len(result["candidates"]) > 1


def test_not_found_and_bad_input(store) -> None:
    assert get_product_details(store, product_id=9999)["status"] == "not_found"
    assert get_product_details(store, product_name="Stradivarius 1715")["status"] == "not_found"
    assert get_product_details(store)["status"] == "error"


def test_active_promotions(store) -> None:
    result = list_active_promotions(store)
    by_id = {p["product_id"]: p for p in result["active_promotions"]}
    assert set(by_id) == {90, 94, 121, 127}
    assert by_id[121]["discount_percent"] == 20.0
    assert by_id[121]["original_price_brl"] == 549.0
    assert by_id[121]["promotional_price_brl"] == 439.2
    assert result["pix_discount_applicable"] is False


def test_black_friday_is_reported_as_over(store) -> None:
    result = list_active_promotions(store, campaign_query="black friday")
    assert result["campaign_active"] is False
    assert result["matching_inactive_campaigns"] == ["Black Friday"]
    assert "Never promise" in result["message"]


def test_product_with_active_promotion_shows_both_prices(store) -> None:
    product = get_product_details(store, product_id=90)["product"]
    promo = product["active_promotion"]
    assert promo["original_price_brl"] == 2399.0
    assert promo["discount_percent"] == 18.0
    assert promo["promotional_price_brl"] == 1967.18


def test_resolve_category_variants(store) -> None:
    assert resolve_category(store, "5") == 5
    assert resolve_category(store, "Baixos") == 2
    assert resolve_category(store, "contrabaixo") == 2
    assert resolve_category(store, "Teclados e Pianos") == 4
    assert resolve_category(store, "pedal") is None
