"""Tests for payment/shipping rules, opening hours and complaint registration (FR4, FR5, FR8, A2, A5)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from emporio.data import load_store
from emporio.data.loader import CSV_FILES, POLICY_FILE
from emporio.tools.complaints import register_complaint
from emporio.tools.policies import (
    calculate_purchase_conditions,
    get_opening_hours_status,
    installment_options,
)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
HAS_DATA = all((DATA_DIR / n).is_file() for n in [*CSV_FILES.values(), POLICY_FILE])
needs_data = pytest.mark.skipif(not HAS_DATA, reason="challenge files not in data/ (see data/README.md)")
TZ = ZoneInfo("America/Campo_Grande")


@pytest.fixture(scope="module")
def store():
    return load_store(DATA_DIR)


# --- Installments (manual 3.1, preferred over the R$ 100 table minimum: assumption A2) ---


def test_installments_under_50_are_not_split() -> None:
    assert installment_options(45.0) == [{"installments": 1, "installment_value_brl": 45.0}]


def test_installment_tiers() -> None:
    def max_for(total: float) -> int:
        return max(o["installments"] for o in installment_options(total))

    assert max_for(150.0) == 3  # 4x would be R$ 37.50 < R$ 80
    assert max_for(400.0) == 5  # 5x = R$ 80; 6x = R$ 66.67
    assert max_for(480.0) == 6  # 6x = R$ 80, but 7x = R$ 68.57 < R$ 100
    assert max_for(1200.0) == 12  # 12x = R$ 100
    assert max_for(1199.0) == 11  # 12x = R$ 99.92 < R$ 100


@needs_data
def test_pix_discount_on_list_price(store) -> None:
    # Takamine GD20 (95): R$ 2,199, no active promotion.
    result = calculate_purchase_conditions(store, 95)
    assert result["active_promotion"] is None
    assert result["pix"]["pix_discount_applied"] is True
    assert result["pix"]["total_brl"] == 2089.05
    assert result["credit_card"]["max_installments"] == 12
    assert result["split_payment_allowed"] is True


@needs_data
def test_no_pix_discount_on_promotional_price(store) -> None:
    # Crafter HT-100 (90): R$ 2,399 with 18% off = R$ 1,967.18; PIX does not stack.
    result = calculate_purchase_conditions(store, 90)
    assert result["total_brl"] == 1967.18
    assert result["pix"]["pix_discount_applied"] is False
    assert result["pix"]["total_brl"] == 1967.18
    assert "6.2" in result["pix"]["reason"]


@needs_data
def test_split_payment_threshold_and_quantity(store) -> None:
    assert calculate_purchase_conditions(store, 81)["split_payment_allowed"] is False  # R$ 599.90
    four = calculate_purchase_conditions(store, 81, quantity=4)  # R$ 2,399.60
    assert four["total_brl"] == 2399.6
    assert four["split_payment_allowed"] is True


@needs_data
def test_metro_shipping(store) -> None:
    cheap = calculate_purchase_conditions(store, 127, in_campo_grande_metro=True)  # R$ 323.10 on sale
    assert cheap["shipping"]["fee_brl"] == 35.0
    pricey = calculate_purchase_conditions(store, 81, in_campo_grande_metro=True)  # R$ 599.90
    assert pricey["shipping"]["free"] is True
    outside = calculate_purchase_conditions(store, 81, in_campo_grande_metro=False)
    assert outside["shipping"]["fee_brl"] is None
    assert "CEP" in outside["shipping"]["note"]


@needs_data
def test_unavailable_product_and_stock_notes(store) -> None:
    discontinued = calculate_purchase_conditions(store, 136)
    assert discontinued["available_for_purchase"] is False
    assert "alternatives" in discontinued["availability_note"]
    too_many = calculate_purchase_conditions(store, 95, quantity=10)  # 5 in stock
    assert "Only 5" in too_many["stock_note"]
    assert calculate_purchase_conditions(store, 9999)["status"] == "not_found"
    json.dumps(calculate_purchase_conditions(store, 95), ensure_ascii=False)


# --- Opening hours (manual 2) ---


@pytest.mark.parametrize(
    ("moment", "is_open"),
    [
        (datetime(2026, 12, 3, 10, 0, tzinfo=TZ), True),  # Thursday morning
        (datetime(2026, 12, 3, 18, 0, tzinfo=TZ), False),  # Thursday, closing time
        (datetime(2026, 12, 5, 12, 59, tzinfo=TZ), True),  # Saturday before 13:00
        (datetime(2026, 12, 5, 13, 0, tzinfo=TZ), False),  # Saturday at 13:00
        (datetime(2026, 12, 6, 11, 0, tzinfo=TZ), False),  # Sunday
    ],
)
def test_open_or_closed(moment, is_open) -> None:
    assert get_opening_hours_status(moment)["is_open"] is is_open


def test_next_opening() -> None:
    saturday_afternoon = get_opening_hours_status(datetime(2026, 12, 5, 15, 0, tzinfo=TZ))
    assert saturday_afternoon["next_opening"] == "segunda-feira, 2026-12-07, 09:00"
    early = get_opening_hours_status(datetime(2026, 12, 3, 7, 30, tzinfo=TZ))
    assert early["next_opening"] == "quinta-feira, 2026-12-03, 09:00"


# --- Complaints (manual 7.3, assumption A5) ---


def test_complaint_is_appended_to_jsonl(tmp_path: Path) -> None:
    now = datetime(2026, 12, 6, 11, 0, tzinfo=TZ)  # Sunday: team offline
    first = register_complaint(tmp_path, now, "Instrumento chegou com a tampa riscada", "Ana", "ana@x.com", 4)
    second = register_complaint(tmp_path, now, "Atraso na entrega")
    assert first["status"] == "registered"
    assert first["reply_within"] == "24 business hours"
    assert "segunda-feira" in first["handoff_note"]
    lines = (tmp_path / "complaints.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    assert [r["complaint_id"] for r in records] == [first["complaint_id"], second["complaint_id"]]
    assert records[0]["order_id"] == 4
    assert records[1]["customer_name"] is None


def test_empty_complaint_is_rejected(tmp_path: Path) -> None:
    result = register_complaint(tmp_path, datetime(2026, 12, 3, 10, 0, tzinfo=TZ), "   ")
    assert result["status"] == "error"
    assert not (tmp_path / "complaints.jsonl").exists()
