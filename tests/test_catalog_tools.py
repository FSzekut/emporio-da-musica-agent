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


# --- Behaviors settled by comparing with the parallel Gemini implementation (2026-12-03) ---


def test_price_cap_uses_promotional_price(store) -> None:
    # Ohana CK-20 (121) lists at R$ 549 but costs R$ 439.20 with its 20% promotion.
    result = search_products(store, category="ukulele", max_price=450, limit=20)
    by_id = {p["product_id"]: p for p in result["results"]}
    assert 121 in by_id
    assert by_id[121]["price_brl"] == 549.0
    assert by_id[121]["price_today_brl"] == 439.2


def test_category_filter_excludes_other_categories(store) -> None:
    # Ukulele 128's description mentions "violão"; it must not show up as an acoustic guitar.
    result = search_products(store, query="violões", max_price=600, limit=20)
    assert 128 not in {p["product_id"] for p in result["results"]}
    assert all(p["category"] == "Violões" for p in result["results"])


@pytest.mark.parametrize(
    ("name", "expected_id"),
    [("takamine gd 20", 95), ("Takamine GD-20", 95), ("Fender Strato", 145)],
)
def test_loose_product_names(store, name, expected_id) -> None:
    result = get_product_details(store, product_name=name)
    assert result["status"] == "ok"
    assert result["product"]["product_id"] == expected_id


@pytest.mark.parametrize("query", ["amplificador", "pedal de distorção", "palhetas", "case para violão"])
def test_accessory_queries_are_redirected(store, query) -> None:
    result = search_products(store, query=query)
    assert result["status"] == "out_of_scope_accessory"
    assert "instruments only" in result["message"]


def test_preamp_is_an_instrument_feature_not_an_accessory(store) -> None:
    result = search_products(store, query="violão com pré-amplificador", only_available=False)
    assert result["status"] == "ok"
    assert {99, 105} <= {p["product_id"] for p in result["results"]}


def test_portuguese_colors_match_english_specs(store) -> None:
    # Basses 137 and 138 are "Black" in specs; acoustic guitars 89 and 104 say "Preto" in the name.
    basses = search_products(store, query="baixo preto", only_available=False)
    assert {137, 138} <= {p["product_id"] for p in basses["results"]}
    guitars = search_products(store, query="violão preta", only_available=False)
    assert {89, 104} <= {p["product_id"] for p in guitars["results"]}
    # No electric guitar is black, and the search says so instead of inventing one.
    assert search_products(store, query="guitarra preta", only_available=False)["results"] == []


def test_conflict_details_include_reason(store) -> None:
    product = get_product_details(store, product_id=142)["product"]
    assert "88 teclas" in product["conflict_reason"]
    assert "specs" in product["authoritative_fields"]


# --- No exact match: say what is missing, then offer what the store has (suggested by Fernando, 2026-12-03) ---


def test_no_black_guitar_offers_other_guitars(store) -> None:
    result = search_products(store, query="guitarra preta")
    assert result["results"] == []
    assert result["no_exact_match"] is True
    assert result["relaxed_filters"] == ["words: preta"]
    alternatives = result["alternatives"]
    assert 1 <= len(alternatives) <= 3
    assert all(a["category"] == "Guitarras" and a["available_for_purchase"] for a in alternatives)
    assert "não temos" in result["message"]


def test_price_cap_too_low_offers_closest_above(store) -> None:
    # The cheapest available electric guitar costs more than R$ 1,000.
    result = search_products(store, category="guitarra", max_price=1000)
    assert result["results"] == []
    assert "price range" in result["relaxed_filters"]
    cheapest = min(
        float(r["price_brl"])
        for _, r in store.products[store.products["category_id"] == 1].iterrows()
        if is_available_for_purchase(r)
    )
    assert result["alternatives"][0]["price_today_brl"] == cheapest


def test_single_digit_narrows_the_search(store) -> None:
    result = search_products(store, query="violão 7 cordas", only_available=False, limit=20)
    names = [p["name"] for p in result["results"]]
    assert names and all("7 Cordas" in name for name in names)
    assert len(names) == 5  # 109 to 113, the 7-string guitars


def test_number_matches_whole_words_only(store) -> None:
    result = search_products(store, query="baixo 4", only_available=False, limit=20)
    # "4X" in a bass name is not the number 4; the match comes from the strings spec "4" as a whole word.
    assert all(p["category"] == "Baixos" for p in result["results"])


def test_stopwords_are_ignored(store) -> None:
    with_words = search_products(store, query="violão de nylon para estudantes", limit=20)
    without = search_products(store, query="violão nylon estudantes", limit=20)
    assert [p["product_id"] for p in with_words["results"]] == [p["product_id"] for p in without["results"]]
    assert with_words["results"]


def test_no_alternatives_without_a_category(store) -> None:
    result = search_products(store, query="stradivarius")
    assert result["results"] == []
    assert "alternatives" not in result
