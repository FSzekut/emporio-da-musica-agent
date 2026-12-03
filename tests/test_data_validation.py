"""Tests for the two-tier data validator (Spec 5.1 hard checks, 5.2 soft warnings)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from emporio.data import DataValidationError, is_available_for_purchase, load_store
from emporio.data.loader import CSV_FILES, POLICY_FILE, read_csv_tables
from emporio.data.validator import build_store, find_hard_problems

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
HAS_CHALLENGE_DATA = all((DATA_DIR / name).is_file() for name in [*CSV_FILES.values(), POLICY_FILE])
needs_data = pytest.mark.skipif(
    not HAS_CHALLENGE_DATA, reason="challenge files not in data/ (see data/README.md)"
)


def _frame(rows: list[dict[str, str]]) -> pd.DataFrame:
    return pd.DataFrame(rows, dtype=str)


def valid_tables() -> dict[str, pd.DataFrame]:
    """A tiny, structurally valid dataset to break one rule at a time."""
    return {
        "categories": _frame([{"category_id": "1", "name": "Violões", "description": "d"}]),
        "customers": _frame([{
            "customer_id": "1", "name": "Ana", "phone": "(67) 99999-0000",
            "email": "ana@x.com", "city": "Campo Grande",
        }]),
        "products": _frame([{
            "product_id": "10", "price_brl": "999.9", "name": "Yamaha F310", "category_id": "1",
            "description": "Violão Yamaha de aço", "stock_quantity": "3", "status": "active",
            "specs": '{"strings": "6"}', "created_at": "2024-01-01",
        }]),
        "orders": _frame([{
            "order_id": "1", "customer_id": "1", "order_date": "2026-01-10", "status": "delivered",
            "total_brl": "999.9", "payment_method": "pix", "tracking_code": "BR123456789BR",
            "estimated_delivery": "2026-01-15", "notes": "",
        }]),
        "order_items": _frame([{"order_id": "1", "quantity": "1", "product_id": "10"}]),
        "promotions": _frame([{
            "promotion_id": "1", "product_id": "10", "discount_percent": "10",
            "description": "Black Friday", "is_active": "0",
        }]),
    }


def test_valid_synthetic_data_has_no_problems() -> None:
    store = build_store(valid_tables(), "--- Página 1 ---\nManual")
    assert store.audit.warnings == []
    assert store.specs[10] == {"strings": "6"}


@pytest.mark.parametrize(
    ("table", "column", "value", "expected"),
    [
        ("products", "price_brl", "0", "products.price_brl"),
        ("products", "price_brl", "NaN", "products.price_brl"),
        ("products", "price_brl", "inf", "products.price_brl"),
        ("products", "stock_quantity", "-1", "products.stock_quantity"),
        ("products", "stock_quantity", "2.5", "products.stock_quantity"),
        ("products", "status", "sold_out", "products.status"),
        ("products", "specs", "not json", "products.specs"),
        ("products", "category_id", "99", "products.category_id -> categories"),
        ("promotions", "discount_percent", "150", "promotions.discount_percent"),
        ("promotions", "is_active", "yes", "promotions.is_active"),
        ("orders", "order_date", "10/01/2026", "orders.order_date"),
        ("orders", "estimated_delivery", "soon", "orders.estimated_delivery"),
        ("orders", "status", "lost", "orders.status"),
        ("orders", "customer_id", "7", "orders.customer_id -> customers"),
        ("order_items", "quantity", "0", "order_items.quantity"),
        ("order_items", "product_id", "77", "order_items.product_id -> products"),
        ("customers", "customer_id", "", "customers: empty customer_id"),
    ],
)
def test_hard_validation_catches_broken_values(table, column, value, expected) -> None:
    tables = valid_tables()
    tables[table].loc[0, column] = value
    problems = find_hard_problems(tables, "manual")
    assert any(expected in problem for problem in problems), problems


def test_duplicate_primary_key_is_rejected() -> None:
    tables = valid_tables()
    tables["products"] = pd.concat([tables["products"], tables["products"]], ignore_index=True)
    with pytest.raises(DataValidationError, match="duplicated product_id"):
        build_store(tables, "manual")


def test_missing_column_and_empty_manual_are_reported_together() -> None:
    tables = valid_tables()
    tables["orders"] = tables["orders"].drop(columns=["tracking_code"])
    with pytest.raises(DataValidationError) as excinfo:
        build_store(tables, "   ")
    problems = excinfo.value.problems
    assert any("orders: missing column(s) tracking_code" in p for p in problems)
    assert any("policy manual" in p for p in problems)


def test_missing_files_are_listed(tmp_path: Path) -> None:
    with pytest.raises(DataValidationError) as excinfo:
        read_csv_tables(tmp_path)
    assert len(excinfo.value.problems) == len(CSV_FILES)


def test_availability_rule() -> None:
    assert is_available_for_purchase({"status": "active", "stock_quantity": 2})
    assert not is_available_for_purchase({"status": "active", "stock_quantity": 0})
    assert not is_available_for_purchase({"status": "discontinued", "stock_quantity": 13})
    assert not is_available_for_purchase({"status": "coming_soon", "stock_quantity": 2})


@pytest.fixture(scope="module")
def store():
    return load_store(DATA_DIR)


@needs_data
def test_challenge_data_passes_hard_validation(store) -> None:
    assert len(store.categories) == 9
    assert len(store.products) == 65
    assert len(store.customers) == 50
    assert len(store.orders) == 20
    assert len(store.order_items) == 22
    assert len(store.promotions) == 25
    assert int(store.promotions["is_active"].sum()) == 4
    assert "--- Página 1 ---" in store.policy_text
    assert "Direito de Arrependimento" in store.policy_text


@needs_data
@pytest.mark.parametrize(
    ("code", "ids"),
    [
        ("NON_ACTIVE_WITH_STOCK", {130, 136}),
        ("COMING_SOON_IN_ORDERS", {130}),
        ("EMPTY_CATEGORY", {6, 7, 8}),
        ("DUPLICATE_CUSTOMER_EMAIL", {11, 43}),
        ("ORDER_TOTAL_MISMATCH", {3, 20}),
        ("PRODUCT_RECORD_CONFLICT", {135, 136, 137, 139, 140, 142, 144}),
    ],
)
def test_challenge_data_soft_warnings(store, code, ids) -> None:
    assert store.audit.ids_for(code) == ids


@needs_data
def test_record_conflicts_spare_consistent_products(store) -> None:
    # 138 (Music Man StingRay), 141 (Yamaha Stage Custom) and 143 (Nord Stage) agree with their names.
    assert not {138, 141, 143} & store.conflict_product_ids
    assert set(store.conflict_reasons) == store.conflict_product_ids
    assert "5 cordas" in store.conflict_reasons[137]
    assert "88 teclas" in store.conflict_reasons[142]
    assert store.audit.codes() == {
        "NON_ACTIVE_WITH_STOCK", "COMING_SOON_IN_ORDERS", "EMPTY_CATEGORY",
        "DUPLICATE_CUSTOMER_EMAIL", "ORDER_TOTAL_MISMATCH", "PRODUCT_RECORD_CONFLICT",
    }
