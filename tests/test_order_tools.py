"""Tests for verified order lookup and return/warranty windows (FR6, FR4, A1, A8)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from emporio.data import load_store
from emporio.data.loader import CSV_FILES, POLICY_FILE
from emporio.tools.orders import get_order_status, return_windows

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
pytestmark = pytest.mark.skipif(
    not all((DATA_DIR / n).is_file() for n in [*CSV_FILES.values(), POLICY_FILE]),
    reason="challenge files not in data/ (see data/README.md)",
)
TODAY = date(2026, 12, 3)


@pytest.fixture(scope="module")
def store():
    return load_store(DATA_DIR)


@pytest.mark.parametrize(
    ("order_id", "contact"),
    [(4, None), (4, ""), (None, "lucas.mendes@jmail.com"), ("abc", "lucas.mendes@jmail.com")],
)
def test_both_order_number_and_contact_are_required(store, order_id, contact) -> None:
    result = get_order_status(store, order_id, contact, TODAY)
    assert result["verified"] is False
    assert "order number" in result["message"]


def test_wrong_contact_and_unknown_order_get_the_same_answer(store) -> None:
    wrong_contact = get_order_status(store, 4, "someone@else.com", TODAY)
    unknown_order = get_order_status(store, 999, "lucas.mendes@jmail.com", TODAY)
    assert wrong_contact == unknown_order
    assert wrong_contact["verified"] is False
    assert wrong_contact["reason"] == "not_verified"
    assert "lucas" not in json.dumps(wrong_contact).lower()


def test_another_customers_contact_is_refused(store) -> None:
    # Order 4 belongs to Lucas; Pedro's (valid) e-mail must not open it.
    assert get_order_status(store, 4, "pedro.oliveira@jmail.com", TODAY)["verified"] is False


@pytest.mark.parametrize(
    "contact",
    ["lucas.mendes@jmail.com", "  LUCAS.MENDES@JMAIL.COM ", "(67) 99812-3456", "67998123456",
     "+55 67 99812-3456", "99812-3456"],
)
def test_email_and_phone_formats_are_accepted(store, contact) -> None:
    result = get_order_status(store, 4, contact, TODAY)
    assert result["verified"] is True
    assert result["order_id"] == 4
    assert result["customer_first_name"] == "Lucas"


@pytest.mark.parametrize("contact", ["99812", "12345678", "lucas.mendes@jmail.co"])
def test_partial_or_wrong_contact_is_refused(store, contact) -> None:
    assert get_order_status(store, 4, contact, TODAY)["verified"] is False


def test_duplicate_email_is_disambiguated_by_order_number(store) -> None:
    # bruno.martins@jmail.com belongs to customers 11 and 43; order 10 is customer 11's.
    result = get_order_status(store, "#10", "bruno.martins@jmail.com", TODAY)
    assert result["verified"] is True
    assert result["status"] == "confirmed"
    assert result["total_brl"] == 8732.0


def test_verified_order_details(store) -> None:
    result = get_order_status(store, 8, "anacarol.ferreira@coldmail.com", TODAY)
    assert result["status"] == "shipped"
    assert result["tracking_code"]
    assert result["items"] and all(i["name"] for i in result["items"])
    assert "email" not in result and "phone" not in result
    json.dumps(result, ensure_ascii=False)


def test_old_delivered_order_is_past_every_window(store) -> None:
    result = get_order_status(store, 4, "lucas.mendes@jmail.com", TODAY)
    windows = result["return_and_warranty"]
    assert windows["receipt_date_proxy"] == "2025-12-22"
    assert windows["receipt_is_proxy"] is True
    assert windows["regret_7d"]["eligible"] is False
    assert windows["defect_exchange_30d"]["eligible"] is False
    assert windows["legal_warranty_90d"]["eligible"] is False
    assert "6 months to 2 years" in windows["legal_warranty_90d"]["reason"]


def test_reference_date_moves_the_windows(store) -> None:
    # Order 7: bought 2026-02-03, estimated delivery 2026-02-17.
    on_day_3 = get_order_status(store, 7, "leticia.rocha@jmail.com", date(2026, 2, 20))["return_and_warranty"]
    assert on_day_3["regret_7d"] == {"eligible": True, "days_left": 4, "reason": on_day_3["regret_7d"]["reason"]}
    assert on_day_3["defect_exchange_30d"]["eligible"] is True
    later = get_order_status(store, 7, "leticia.rocha@jmail.com", date(2026, 3, 10))["return_and_warranty"]
    assert later["regret_7d"]["eligible"] is False
    assert later["defect_exchange_30d"]["eligible"] is False
    assert later["legal_warranty_90d"]["eligible"] is True


def test_windows_edges() -> None:
    bought, received = date(2026, 1, 1), date(2026, 1, 10)
    assert return_windows("delivered", bought, received, date(2026, 1, 17))["regret_7d"]["eligible"] is True
    assert return_windows("delivered", bought, received, date(2026, 1, 18))["regret_7d"]["eligible"] is False
    assert return_windows("delivered", bought, received, date(2026, 1, 31))["defect_exchange_30d"]["eligible"]
    assert not return_windows("delivered", bought, received, date(2026, 2, 1))["defect_exchange_30d"]["eligible"]


def test_not_received_and_cancelled_orders(store) -> None:
    pending = get_order_status(store, 13, "fernanda.ribeiro@coldmail.com", TODAY)["return_and_warranty"]
    assert pending["regret_7d"]["eligible"] is None
    assert "Not received" in pending["regret_7d"]["reason"]
    cancelled = get_order_status(store, 17, "matheus.correia@hayoo.com.br", TODAY)
    assert cancelled["notes"].startswith("Pedido cancelado")
    assert cancelled["return_and_warranty"]["regret_7d"]["eligible"] is None
