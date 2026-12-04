"""Verified order lookup with return and warranty windows (Spec FR4, FR6; assumptions A1 and A8).

Order data is personal data (LGPD). Nothing about an order is returned until the customer proves it is theirs with
the order number plus the e-mail or phone on that order, and a failed check never reveals whether the order exists.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from emporio.data.store import StoreData

REGRET_DAYS = 7  # manual 4.1, counted from receipt
DEFECT_EXCHANGE_DAYS = 30  # manual 4.2, counted from purchase
LEGAL_WARRANTY_DAYS = 90  # manual 8.1, counted from receipt

VERIFICATION_FAILED = {
    "verified": False,
    # Same reason for a wrong contact and an unknown order, so the answer can't reveal which orders exist.
    "reason": "not_verified",
    "message": (
        "Could not verify this order. Ask the customer to check the order number and the e-mail or phone "
        "used in the purchase. Don't say whether the order exists."
    ),
}


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _phone_matches(given: str, on_file: str) -> bool:
    """Compare phones by digits; accept with or without +55 and with or without the area code."""
    given_digits, file_digits = _digits(given), _digits(on_file)
    if len(given_digits) in (12, 13) and given_digits.startswith("55"):
        given_digits = given_digits[2:]
    if len(given_digits) < 8:
        return False
    return given_digits == file_digits or given_digits == file_digits[2:]


def _contact_matches(given: str, email: str, phone: str) -> bool:
    given = given.strip()
    if "@" in given:
        return given.lower() == email.strip().lower()
    return _phone_matches(given, phone)


def _parse_order_id(order_id: Any) -> int | None:
    text = str(order_id).strip().lstrip("#")
    return int(text) if text.isdigit() else None


def _window(eligible: bool | None, days_left: int | None, reason: str) -> dict[str, Any]:
    return {"eligible": eligible, "days_left": days_left, "reason": reason}


def return_windows(status: str, order_date: date, receipt: date | None, today: date) -> dict[str, Any]:
    """Which return and warranty rules still apply to an order on `today`."""
    windows: dict[str, Any] = {"reference_date": today.isoformat()}
    days_since_order = (today - order_date).days
    windows["days_since_order"] = days_since_order

    if status == "cancelled":
        reason = "Order was cancelled; return and warranty rules don't apply."
        windows.update({
            "regret_7d": _window(None, None, reason),
            "defect_exchange_30d": _window(None, None, reason),
            "legal_warranty_90d": _window(None, None, reason),
        })
        return windows

    defect_left = DEFECT_EXCHANGE_DAYS - days_since_order
    windows["defect_exchange_30d"] = _window(
        defect_left >= 0,
        max(defect_left, 0),
        "Manufacturing defects can be exchanged up to 30 days after purchase (manual 4.2). After that, the "
        "manufacturer's warranty applies and the store can mediate.",
    )

    if receipt is None:
        not_started = "Not received yet, so the window starts when the product is delivered."
        windows["regret_7d"] = _window(None, None, not_started)
        windows["legal_warranty_90d"] = _window(None, None, not_started)
        return windows

    days_since_receipt = (today - receipt).days
    windows["receipt_date_proxy"] = receipt.isoformat()
    windows["receipt_is_proxy"] = True
    windows["days_since_receipt"] = days_since_receipt
    regret_left = REGRET_DAYS - days_since_receipt
    windows["regret_7d"] = _window(
        regret_left >= 0,
        max(regret_left, 0),
        "Online purchases can be returned without reason up to 7 days after receipt, unused, in the original "
        "packaging (manual 4.1). Receipt date is estimated from the expected delivery date.",
    )
    warranty_left = LEGAL_WARRANTY_DAYS - days_since_receipt
    windows["legal_warranty_90d"] = _window(
        warranty_left >= 0,
        max(warranty_left, 0),
        "Legal warranty against manufacturing defects: 90 days from receipt (manual 8.1). Manufacturers usually "
        "add 6 months to 2 years (manual 8.2), per the product's warranty certificate.",
    )
    return windows


def get_order_status(store: StoreData, order_id: Any, email_or_phone: str | None, today: date) -> dict[str, Any]:
    """Order details for a verified customer, with return and warranty windows as of `today`."""
    parsed_id = _parse_order_id(order_id) if order_id is not None else None
    contact = (email_or_phone or "").strip()
    if parsed_id is None or not contact:
        return {
            "verified": False,
            "reason": "missing_or_invalid_input",
            "message": "Ask for both the order number and the e-mail or phone used in the purchase.",
        }

    order = store.orders[store.orders["order_id"] == parsed_id]
    if order.empty:
        return dict(VERIFICATION_FAILED)
    order_row = order.iloc[0]
    customer = store.customers[store.customers["customer_id"] == int(order_row["customer_id"])].iloc[0]
    if not _contact_matches(contact, str(customer["email"]), str(customer["phone"])):
        return dict(VERIFICATION_FAILED)

    items = store.order_items[store.order_items["order_id"] == parsed_id].merge(
        store.products[["product_id", "name"]], on="product_id", how="left"
    )
    status = str(order_row["status"])
    order_date = date.fromisoformat(str(order_row["order_date"]))
    estimated = str(order_row["estimated_delivery"]).strip()
    receipt = date.fromisoformat(estimated) if status == "delivered" and estimated else None

    return {
        "verified": True,
        "order_id": parsed_id,
        "customer_first_name": str(customer["name"]).split()[0],
        "city": str(customer["city"]),
        "status": status,
        "order_date": order_date.isoformat(),
        "estimated_delivery": estimated or None,
        "tracking_code": str(order_row["tracking_code"]).strip() or None,
        "payment_method": str(order_row["payment_method"]),
        "total_brl": round(float(order_row["total_brl"]), 2),
        "notes": str(order_row["notes"]).strip() or None,
        "items": [
            {"product_id": int(r.product_id), "name": str(r.name), "quantity": int(r.quantity)}
            for r in items.itertuples()
        ],
        "return_and_warranty": return_windows(status, order_date, receipt, today),
    }
