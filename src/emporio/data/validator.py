"""Two-tier validation of the challenge data.

Hard validations (Spec 5.1) collect every structural problem and raise `DataValidationError`, so the agent never
starts on broken data. Soft checks (Spec 5.2) return non-blocking `DataWarning`s for anomalies that the challenge files
really contain and that the agent must handle instead of crash on.
"""

from __future__ import annotations

import json
import math
import re
from datetime import date
from typing import Any

import pandas as pd

from emporio.data.store import AuditReport, DataValidationError, DataWarning, StoreData
from emporio.text import fold as _fold

REQUIRED_COLUMNS: dict[str, list[str]] = {
    "categories": ["category_id", "name", "description"],
    "customers": ["customer_id", "name", "phone", "email", "city"],
    "order_items": ["order_id", "quantity", "product_id"],
    "orders": [
        "order_id", "customer_id", "order_date", "status", "total_brl", "payment_method",
        "tracking_code", "estimated_delivery", "notes",
    ],
    "products": [
        "product_id", "price_brl", "name", "category_id", "description", "stock_quantity",
        "status", "specs", "created_at",
    ],
    "promotions": ["promotion_id", "product_id", "discount_percent", "description", "is_active"],
}
PRIMARY_KEYS = {
    "categories": "category_id",
    "customers": "customer_id",
    "orders": "order_id",
    "products": "product_id",
    "promotions": "promotion_id",
}
PRODUCT_STATUSES = {"active", "discontinued", "coming_soon"}
ORDER_STATUSES = {"pending", "confirmed", "shipped", "delivered", "cancelled"}

# Brands that appear in the catalog, plus model names that imply a brand. Used only to flag records whose
# description names a different brand than the product name (assumption A6).
KNOWN_BRANDS = [
    "Music Man", "Fender", "Ibanez", "Yamaha", "Pearl", "Tama", "Korg", "Roland", "Nord", "Gibson",
    "PRS", "Tagima", "Giannini", "Takamine", "Taylor", "Martin", "Crafter", "Kala", "Kalani", "Ohana",
    "Rozini", "Shelby", "Casio", "Squier", "Epiphone", "Mapex", "Ludwig",
]
MODEL_BRAND_HINTS = {"precision": "Fender", "jazz bass": "Fender", "stingray": "Music Man"}
COUNT_PATTERN = re.compile(r"(\d+)\s*(cordas|teclas)")
COUNT_SPEC_KEYS = {"cordas": "strings", "teclas": "keys"}
TOTAL_TOLERANCE_BRL = 0.01


def _is_int(value: str) -> bool:
    return bool(re.fullmatch(r"-?\d+", value.strip()))


def _is_number(value: str) -> bool:
    try:
        parsed = float(value)
    except ValueError:
        return False
    return math.isfinite(parsed)


def _is_iso_date(value: str) -> bool:
    try:
        date.fromisoformat(value.strip())
    except ValueError:
        return False
    return True


def find_hard_problems(tables: dict[str, pd.DataFrame], policy_text: str) -> list[str]:
    """Return every hard-validation problem (empty list means the data is structurally sound)."""
    problems: list[str] = []

    for table, columns in REQUIRED_COLUMNS.items():
        if table not in tables:
            problems.append(f"Table '{table}' is missing")
            continue
        absent = [column for column in columns if column not in tables[table].columns]
        if absent:
            problems.append(f"{table}: missing column(s) {', '.join(absent)}")
    if not policy_text.strip():
        problems.append("policy manual: no text could be extracted from the PDF")
    if problems:
        return problems  # Column checks below assume the schema is there.

    for table, key in PRIMARY_KEYS.items():
        values = tables[table][key].str.strip()
        if (values == "").any():
            problems.append(f"{table}: empty {key}")
        bad = values[(values != "") & ~values.map(_is_int)]
        if not bad.empty:
            problems.append(f"{table}: non-integer {key} {sorted(bad.tolist())}")
        duplicated = values[values.duplicated()]
        if not duplicated.empty:
            problems.append(f"{table}: duplicated {key} {sorted(set(duplicated.tolist()))}")

    products, orders = tables["products"], tables["orders"]

    def check_numbers(table: str, column: str, valid, rule: str, integer: bool = False) -> None:
        for raw in tables[table][column]:
            ok_type = _is_int(raw) if integer else _is_number(raw)
            if not ok_type or not valid(float(raw)):
                problems.append(f"{table}.{column}: value {raw!r} breaks rule '{rule}'")

    check_numbers("products", "price_brl", lambda v: v > 0, "> 0")
    check_numbers("products", "stock_quantity", lambda v: v >= 0, "integer >= 0", integer=True)
    check_numbers("promotions", "discount_percent", lambda v: 0 < v <= 100, "in (0, 100]")
    check_numbers("order_items", "quantity", lambda v: v > 0, "integer > 0", integer=True)
    check_numbers("orders", "total_brl", lambda v: v >= 0, ">= 0")

    for raw in orders["order_date"]:
        if not _is_iso_date(raw):
            problems.append(f"orders.order_date: {raw!r} is not an ISO date")
    for raw in orders["estimated_delivery"]:
        if raw.strip() and not _is_iso_date(raw):
            problems.append(f"orders.estimated_delivery: {raw!r} is not an ISO date")
    for raw in products["created_at"]:
        if not _is_iso_date(raw):
            problems.append(f"products.created_at: {raw!r} is not an ISO date")

    for product_id, raw in zip(products["product_id"], products["specs"]):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
        if not isinstance(parsed, dict):
            problems.append(f"products.specs: product {product_id} does not hold a JSON object")

    def check_foreign_key(table: str, column: str, parent: str, parent_key: str) -> None:
        known = set(tables[parent][parent_key].str.strip())
        orphans = sorted(set(tables[table][column].str.strip()) - known)
        if orphans:
            problems.append(f"{table}.{column} -> {parent}: unknown id(s) {orphans}")

    check_foreign_key("products", "category_id", "categories", "category_id")
    check_foreign_key("promotions", "product_id", "products", "product_id")
    check_foreign_key("orders", "customer_id", "customers", "customer_id")
    check_foreign_key("order_items", "order_id", "orders", "order_id")
    check_foreign_key("order_items", "product_id", "products", "product_id")

    def check_enum(table: str, column: str, allowed: set[str]) -> None:
        unexpected = sorted(set(tables[table][column].str.strip()) - allowed)
        if unexpected:
            problems.append(f"{table}.{column}: unexpected value(s) {unexpected}")

    check_enum("products", "status", PRODUCT_STATUSES)
    check_enum("orders", "status", ORDER_STATUSES)
    check_enum("promotions", "is_active", {"0", "1"})
    return problems


def _typed(tables: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Cast validated text columns to their real types."""
    typed = {name: frame.copy() for name, frame in tables.items()}
    int_columns = {
        "categories": ["category_id"],
        "customers": ["customer_id"],
        "order_items": ["order_id", "quantity", "product_id"],
        "orders": ["order_id", "customer_id"],
        "products": ["product_id", "category_id", "stock_quantity"],
        "promotions": ["promotion_id", "product_id", "is_active"],
    }
    float_columns = {
        "orders": ["total_brl"],
        "products": ["price_brl"],
        "promotions": ["discount_percent"],
    }
    for table, columns in int_columns.items():
        for column in columns:
            typed[table][column] = typed[table][column].str.strip().astype(int)
    for table, columns in float_columns.items():
        for column in columns:
            typed[table][column] = typed[table][column].str.strip().astype(float)
    typed["products"]["status"] = typed["products"]["status"].str.strip()
    typed["orders"]["status"] = typed["orders"]["status"].str.strip()
    return typed


def _brands_in(text: str) -> set[str]:
    folded = _fold(text)
    found = {brand for brand in KNOWN_BRANDS if re.search(rf"\b{re.escape(brand.lower())}\b", folded)}
    for hint, brand in MODEL_BRAND_HINTS.items():
        if hint in folded:
            found.add(brand)
    return found


def find_record_conflicts(products: pd.DataFrame, specs: dict[int, dict[str, Any]]) -> dict[int, str]:
    """Flag products whose description contradicts the name (brand) or the specs (string/key count)."""
    conflicts: dict[int, str] = {}
    for row in products.itertuples(index=False):
        reasons = []
        name_brands = _brands_in(row.name)
        description_brands = _brands_in(row.description)
        if name_brands and description_brands and not (name_brands & description_brands):
            reasons.append(
                f"name says {'/'.join(sorted(name_brands))}, "
                f"description says {'/'.join(sorted(description_brands))}"
            )
        for count, unit in COUNT_PATTERN.findall(_fold(row.description)):
            spec_value = str(specs[row.product_id].get(COUNT_SPEC_KEYS[unit], "")).strip()
            # In acoustic guitars `strings` holds the material ("nylon", "steel"), not a count.
            if spec_value.isdigit() and spec_value != count:
                reasons.append(f"description says {count} {unit}, specs say {spec_value}")
        if reasons:
            conflicts[row.product_id] = "; ".join(reasons)
    return conflicts


def find_soft_warnings(
    t: dict[str, pd.DataFrame], conflicts: dict[int, str]
) -> AuditReport:
    """Non-blocking anomalies that the agent and the README must account for (Spec 5.2)."""
    products, orders, items = t["products"], t["orders"], t["order_items"]
    warnings: list[DataWarning] = []

    non_active = products[(products["status"] != "active") & (products["stock_quantity"] > 0)]
    if not non_active.empty:
        details = ", ".join(
            f"{r.product_id} ({r.status}, stock {r.stock_quantity})" for r in non_active.itertuples()
        )
        warnings.append(DataWarning(
            "NON_ACTIVE_WITH_STOCK",
            f"Non-active products with stock, treated as unavailable: {details}",
            tuple(sorted(non_active["product_id"])),
        ))

    coming_soon_ids = set(products.loc[products["status"] == "coming_soon", "product_id"])
    sold = items[items["product_id"].isin(coming_soon_ids)]
    if not sold.empty:
        warnings.append(DataWarning(
            "COMING_SOON_IN_ORDERS",
            f"'coming_soon' products appear in past orders: product(s) {sorted(set(sold['product_id']))} "
            f"in order(s) {sorted(set(sold['order_id']))}",
            tuple(sorted(set(sold["product_id"]))),
        ))

    used_categories = set(products["category_id"])
    empty = t["categories"][~t["categories"]["category_id"].isin(used_categories)]
    if not empty.empty:
        warnings.append(DataWarning(
            "EMPTY_CATEGORY",
            "Categories with no products (in scope, nothing listed): "
            + ", ".join(f"{r.category_id} {r.name}" for r in empty.itertuples()),
            tuple(sorted(empty["category_id"])),
        ))

    emails = t["customers"].assign(email_key=t["customers"]["email"].str.strip().str.lower())
    duplicated = emails[emails["email_key"].duplicated(keep=False)]
    for email, group in duplicated.groupby("email_key"):
        warnings.append(DataWarning(
            "DUPLICATE_CUSTOMER_EMAIL",
            f"E-mail {email} is shared by customers {sorted(group['customer_id'])}",
            tuple(sorted(group["customer_id"])),
        ))

    prices = products.set_index("product_id")["price_brl"]
    computed = (items["quantity"] * items["product_id"].map(prices)).groupby(items["order_id"]).sum()
    mismatched = []
    for row in orders.itertuples():
        expected = computed.get(row.order_id, 0.0)
        if abs(expected - row.total_brl) > TOTAL_TOLERANCE_BRL:
            mismatched.append((row.order_id, row.total_brl, round(float(expected), 2)))
    if mismatched:
        warnings.append(DataWarning(
            "ORDER_TOTAL_MISMATCH",
            "Order totals differ from quantity x current price (historical or promotional pricing?): "
            + ", ".join(f"order {o} total {t_} vs {e}" for o, t_, e in mismatched),
            tuple(o for o, _, _ in mismatched),
        ))

    if conflicts:
        warnings.append(DataWarning(
            "PRODUCT_RECORD_CONFLICT",
            "Product descriptions contradict name or specs: "
            + "; ".join(f"{pid}: {why}" for pid, why in sorted(conflicts.items())),
            tuple(sorted(conflicts)),
        ))
    return AuditReport(warnings)


def build_store(tables: dict[str, pd.DataFrame], policy_text: str) -> StoreData:
    """Validate the raw tables and return typed `StoreData`, or raise `DataValidationError`."""
    problems = find_hard_problems(tables, policy_text)
    if problems:
        raise DataValidationError(problems)

    typed = _typed(tables)
    raw_products = tables["products"]
    specs = {int(pid): json.loads(raw) for pid, raw in zip(raw_products["product_id"], raw_products["specs"])}
    conflicts = find_record_conflicts(typed["products"], specs)
    audit = find_soft_warnings(typed, conflicts)
    return StoreData(
        categories=typed["categories"],
        products=typed["products"],
        customers=typed["customers"],
        orders=typed["orders"],
        order_items=typed["order_items"],
        promotions=typed["promotions"],
        policy_text=policy_text,
        specs=specs,
        conflict_product_ids=frozenset(conflicts),
        conflict_reasons=conflicts,
        audit=audit,
    )
