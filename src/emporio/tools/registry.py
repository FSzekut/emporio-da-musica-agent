"""Tool schemas the model sees, and a dispatcher that runs them safely (plan 3.3).

The schema list is built once and never changes order, so the cached prompt prefix (tools, then system) stays valid
across turns. The dispatcher never raises: unknown tools, bad arguments and tool failures come back as
`is_error` results the model can recover from.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from emporio.config import Settings
from emporio.data.store import StoreData
from emporio.tools.catalog import (
    get_product_details,
    list_active_promotions,
    list_categories,
    search_products,
)
from emporio.tools.complaints import register_complaint
from emporio.tools.orders import get_order_status
from emporio.tools.policies import calculate_purchase_conditions

MAX_VERIFICATION_FAILURES = 3


@dataclass
class SessionState:
    """Per-conversation state the tools need. A new conversation starts a new state."""

    failed_verifications: int = 0


@dataclass(frozen=True)
class ToolContext:
    store: StoreData
    settings: Settings
    session: SessionState = field(default_factory=SessionState)


def _verified_order_status(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    """Order lookup with a cap on failed verifications per conversation, against guessing e-mails or phones."""
    if ctx.session.failed_verifications >= MAX_VERIFICATION_FAILURES:
        return {
            "verified": False,
            "locked": True,
            "message": (
                "Too many failed verification attempts in this conversation. Don't try again: tell the customer "
                "you can't confirm the order here and offer the team's contacts (WhatsApp or e-mail) for help."
            ),
        }
    result = get_order_status(ctx.store, args.get("order_id"), args.get("email_or_phone"), ctx.settings.get_today())
    attempted = bool(str(args.get("order_id") or "").strip() and str(args.get("email_or_phone") or "").strip())
    if attempted and result.get("verified") is False:
        ctx.session.failed_verifications += 1
        result["attempts_left"] = MAX_VERIFICATION_FAILURES - ctx.session.failed_verifications
    return result


def _object(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "search_products",
        "description": (
            "Search the store catalog. Use for any question about which instruments exist, prices, stock or "
            "options in a price range ('violões até R$ 1000', 'baixo preto'). Results are sorted by today's price "
            "and include promotions. If nothing matches, the result explains why and may list alternatives."
        ),
        "input_schema": _object({
            "query": {"type": "string", "description": "Words from the customer: model, brand, color, string type."},
            "category": {"type": "string", "description": "Category name or the customer's word for it."},
            "max_price": {"type": "number", "description": "Highest price in BRL the customer will pay."},
            "min_price": {"type": "number", "description": "Lowest price in BRL."},
            "only_available": {
                "type": "boolean",
                "description": "Default true: only products for sale and in stock. False to include the rest.",
            },
            "limit": {"type": "integer", "description": "How many results to return (1-20, default 10)."},
        }),
    },
    {
        "name": "get_product_details",
        "description": (
            "Full details of one product by id or name: price, stock, status, specs, active and expired "
            "promotions, and similar available products when it can't be bought. Use before quoting a "
            "specific product."
        ),
        "input_schema": _object({
            "product_id": {"type": "integer"},
            "product_name": {"type": "string", "description": "Name as the customer wrote it."},
        }),
    },
    {
        "name": "list_categories",
        "description": "All catalog categories with how many products each has and how many are available.",
        "input_schema": _object({}),
    },
    {
        "name": "list_active_promotions",
        "description": (
            "Promotions running now, with original price, discount and promotional price. Pass campaign_query "
            "when the customer asks about a named campaign (e.g. 'Black Friday') to learn whether it is active."
        ),
        "input_schema": _object({
            "category": {"type": "string"},
            "campaign_query": {"type": "string"},
        }),
    },
    {
        "name": "get_order_status",
        "description": (
            "Status of a customer's order, its items and its return and warranty windows. Needs BOTH the order "
            "number and the e-mail or phone used in the purchase; ask for whatever is missing before calling."
        ),
        "input_schema": _object(
            {
                "order_id": {"type": "string", "description": "Order number given by the customer."},
                "email_or_phone": {"type": "string", "description": "E-mail or phone given by the customer."},
            },
            ["order_id", "email_or_phone"],
        ),
    },
    {
        "name": "calculate_purchase_conditions",
        "description": (
            "Exact purchase terms for a product: PIX price, credit-card installments, split payment and "
            "Campo Grande metro shipping. Use whenever the customer asks how much it costs by payment method, "
            "in how many installments, or about shipping."
        ),
        "input_schema": _object(
            {
                "product_id": {"type": "integer"},
                "quantity": {"type": "integer", "description": "Default 1."},
                "in_campo_grande_metro": {
                    "type": "boolean",
                    "description": "True if delivery is in the Campo Grande metro area, false if not; omit if unknown.",
                },
            },
            ["product_id"],
        ),
    },
    {
        "name": "register_complaint",
        "description": (
            "Register a customer complaint for the team, who reply within 24 business hours. Use after listening "
            "to the complaint; returns a protocol number to give the customer."
        ),
        "input_schema": _object(
            {
                "summary": {"type": "string", "description": "What happened, in the customer's terms."},
                "customer_name": {"type": "string"},
                "contact": {"type": "string", "description": "E-mail or phone for the reply."},
                "order_id": {"type": "integer"},
            },
            ["summary"],
        ),
    },
]

_HANDLERS: dict[str, Callable[[ToolContext, dict[str, Any]], dict[str, Any]]] = {
    "search_products": lambda ctx, a: search_products(ctx.store, **a),
    "get_product_details": lambda ctx, a: get_product_details(ctx.store, **a),
    "list_categories": lambda ctx, a: list_categories(ctx.store),
    "list_active_promotions": lambda ctx, a: list_active_promotions(ctx.store, **a),
    "get_order_status": _verified_order_status,
    "calculate_purchase_conditions": lambda ctx, a: calculate_purchase_conditions(ctx.store, **a),
    "register_complaint": lambda ctx, a: register_complaint(ctx.settings.outputs_dir, ctx.settings.get_now(), **a),
}
_ALLOWED_ARGS = {schema["name"]: set(schema["input_schema"]["properties"]) for schema in TOOL_SCHEMAS}


@dataclass
class ToolOutcome:
    name: str
    arguments: dict[str, Any]
    output: dict[str, Any]
    is_error: bool

    def as_content(self) -> str:
        # Compact separators: tool results are uncached input on every later round of the conversation.
        return json.dumps(self.output, ensure_ascii=False, default=str, separators=(",", ":"))


def _resolve_name(name: str) -> str | None:
    if name in _HANDLERS:
        return name
    folded = {known.lower(): known for known in _HANDLERS}
    return folded.get(name.strip().lower())


def dispatch(ctx: ToolContext, name: str, arguments: Any) -> ToolOutcome:
    """Run one tool call and return its result; never raises."""
    resolved = _resolve_name(name)
    if resolved is None:
        return ToolOutcome(name, {}, {"error": f"Unknown tool {name!r}. Available: {sorted(_HANDLERS)}"}, True)
    args = arguments if isinstance(arguments, dict) else {}
    unexpected = sorted(set(args) - _ALLOWED_ARGS[resolved])
    if unexpected:
        expected = sorted(_ALLOWED_ARGS[resolved])
        return ToolOutcome(resolved, args, {"error": f"Unknown argument(s) {unexpected}; expected {expected}"}, True)
    clean = {key: value for key, value in args.items() if value is not None}
    try:
        output = _HANDLERS[resolved](ctx, clean)
    except (TypeError, ValueError, KeyError) as exc:
        return ToolOutcome(resolved, clean, {"error": f"{type(exc).__name__}: {exc}"}, True)
    return ToolOutcome(resolved, clean, output, False)
