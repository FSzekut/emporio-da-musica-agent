"""Payment, installment, shipping and opening-hours rules from the manual (Spec FR4, FR8; assumption A2).

Arithmetic the model should not do in its head: PIX discount, installment tiers, split payment and metro shipping.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any

from emporio.data.store import StoreData, is_available_for_purchase
from emporio.tools.catalog import active_promotion

PIX_DISCOUNT = 0.05  # manual 3, list price only (6.2: not on promotional prices)
SPLIT_PAYMENT_MIN_BRL = 2000.0  # manual 3.1: "acima de R$ 2.000,00"
METRO_FREE_SHIPPING_ABOVE_BRL = 500.0  # manual 5.1
METRO_SHIPPING_FEE_BRL = 35.0
# Manual 3.1 (preferred over the R$ 100 minimum in the summary table, assumption A2).
INSTALLMENT_TIERS = [
    (range(1, 4), None),  # up to 3x: no minimum installment, purchase of at least R$ 50
    (range(4, 7), 80.0),  # 4x to 6x: installment of at least R$ 80
    (range(7, 13), 100.0),  # 7x to 12x: installment of at least R$ 100
]
MIN_PURCHASE_FOR_INSTALLMENTS_BRL = 50.0
OPENING_HOURS = {  # weekday() -> (open, close); Sunday closed. Holidays are not modeled (no calendar in the data).
    0: (time(9), time(18)), 1: (time(9), time(18)), 2: (time(9), time(18)),
    3: (time(9), time(18)), 4: (time(9), time(18)), 5: (time(9), time(13)),
}
WEEKDAYS_PT = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]


def _money(value: float) -> float:
    return round(float(value) + 1e-9, 2)


def installment_options(total: float) -> list[dict[str, Any]]:
    """Every installment count allowed for this total under manual 3.1."""
    if total < MIN_PURCHASE_FOR_INSTALLMENTS_BRL:
        return [{"installments": 1, "installment_value_brl": _money(total)}]
    options = []
    for counts, minimum in INSTALLMENT_TIERS:
        for n in counts:
            value = total / n
            if minimum is None or value >= minimum:
                options.append({"installments": n, "installment_value_brl": _money(value)})
    return options


def calculate_purchase_conditions(
    store: StoreData,
    product_id: int,
    quantity: int = 1,
    in_campo_grande_metro: bool | None = None,
) -> dict[str, Any]:
    """Prices by payment method, installments, split payment and metro shipping for one product."""
    match = store.products[store.products["product_id"] == int(product_id)]
    if match.empty:
        return {"status": "not_found", "message": "No product with this id."}
    quantity = int(quantity)
    if quantity < 1:
        return {"status": "error", "message": "Quantity must be at least 1."}
    row = match.iloc[0]
    unit_price = float(row["price_brl"])
    promo = active_promotion(store, int(row["product_id"]), unit_price)
    unit_today = promo["promotional_price_brl"] if promo else unit_price
    total_today = unit_today * quantity

    result: dict[str, Any] = {
        "status": "ok",
        "product_id": int(row["product_id"]),
        "name": str(row["name"]),
        "quantity": quantity,
        "available_for_purchase": is_available_for_purchase(row),
        "unit_list_price_brl": _money(unit_price),
        "active_promotion": promo,
        "total_brl": _money(total_today),
    }
    if quantity > int(row["stock_quantity"]):
        result["stock_note"] = f"Only {int(row['stock_quantity'])} unit(s) in stock."
    if not result["available_for_purchase"]:
        result["availability_note"] = "This product can't be bought now; offer alternatives before payment terms."

    if promo:
        result["pix"] = {
            "pix_discount_applied": False,
            "total_brl": _money(total_today),
            "reason": "Promotions don't stack: no PIX discount on promotional prices (manual 6.2).",
        }
    else:
        result["pix"] = {
            "pix_discount_applied": True,
            "discount_percent": PIX_DISCOUNT * 100,
            "total_brl": _money(total_today * (1 - PIX_DISCOUNT)),
            "reason": "5% off the list price for PIX (manual 3).",
        }

    options = installment_options(total_today)
    result["credit_card"] = {
        "interest_free": True,
        "max_installments": max(o["installments"] for o in options),
        "options": options,
        "rule": "Up to 3x with no minimum installment (purchases from R$ 50); 4x-6x with installments of at "
        "least R$ 80; 7x-12x with installments of at least R$ 100 (manual 3.1).",
    }
    result["debit_and_boleto_total_brl"] = _money(total_today)
    result["split_payment_allowed"] = total_today > SPLIT_PAYMENT_MIN_BRL

    if in_campo_grande_metro is True:
        free = total_today > METRO_FREE_SHIPPING_ABOVE_BRL
        result["shipping"] = {
            "region": "Campo Grande metropolitan area",
            "fee_brl": 0.0 if free else METRO_SHIPPING_FEE_BRL,
            "free": free,
            "delivery_time": "1 to 3 business days, by the store's own courier (manual 5.1)",
        }
    elif in_campo_grande_metro is False:
        result["shipping"] = {
            "region": "outside Campo Grande metropolitan area",
            "fee_brl": None,
            "note": "Cost depends on CEP, weight and size; PAC 5-12, SEDEX 2-5 or Jadlog 3-8 business days, "
            "insurance included. Large instruments may need a special quote (manual 5.2).",
        }
    else:
        result["shipping"] = {"note": "Ask whether delivery is in the Campo Grande metropolitan area."}
    return result


def get_opening_hours_status(now: datetime) -> dict[str, Any]:
    """Whether the store is open at `now` (store local time) and when it opens next."""
    hours = OPENING_HOURS.get(now.weekday())
    is_open = bool(hours and hours[0] <= now.time() < hours[1])
    result: dict[str, Any] = {
        "local_time": now.strftime("%Y-%m-%d %H:%M"),
        "weekday": WEEKDAYS_PT[now.weekday()],
        "is_open": is_open,
        "hours": "Segunda a sexta 09:00-18:00; sábado 09:00-13:00; domingo e feriados fechado (manual 2)",
        "holidays_note": "Holidays are not in the data; the agent can't tell if today is a holiday.",
    }
    if is_open:
        result["closes_at"] = hours[1].strftime("%H:%M")
        return result
    for offset in range(8):
        day = now.date() + timedelta(days=offset)
        day_hours = OPENING_HOURS.get(day.weekday())
        if not day_hours:
            continue
        opening = datetime.combine(day, day_hours[0], tzinfo=now.tzinfo)
        if opening > now:
            result["next_opening"] = f"{WEEKDAYS_PT[day.weekday()]}, {day.isoformat()}, {opening:%H:%M}"
            break
    return result
