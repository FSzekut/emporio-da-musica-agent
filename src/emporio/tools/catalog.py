"""Catalog and promotion tools (Spec FR2, FR5; plan 3.3 items 1 to 4).

Every price, stock count and discount the agent states comes from these functions. They never raise into the agent
loop: bad input comes back as a dict with a `status` the model can act on.
"""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

from emporio.data.store import StoreData, is_available_for_purchase
from emporio.text import fold, tokens

# Words customers use, mapped to category ids. Explicit on purpose: "violão" does not match "Violões" as a substring,
# and "saxofone" must land in the woodwinds category (in scope, currently empty) instead of "not found".
CATEGORY_ALIASES: dict[str, int] = {
    "guitarra": 1, "guitarras": 1,
    "baixo": 2, "baixos": 2, "contrabaixo": 2, "contrabaixos": 2,
    "bateria": 3, "baterias": 3, "percussao": 3,
    "teclado": 4, "teclados": 4, "piano": 4, "pianos": 4, "sintetizador": 4,
    "violao": 5, "violoes": 5,
    "sopro": 6, "madeiras": 6, "saxofone": 6, "sax": 6, "flauta": 6, "clarinete": 6, "oboe": 6,
    "metais": 7, "trompete": 7, "trombone": 7, "tuba": 7, "trompa": 7,
    "violino": 8, "viola": 8, "violoncelo": 8, "cello": 8, "orquestrais": 8,
    "ukulele": 9, "ukuleles": 9,
}
# Accessories the store does not sell (manual 1 and 7.1). A query about them gets a redirect, not instrument results.
ACCESSORY_TERMS = {
    "amplificador", "amplificadores", "amp", "amps", "pedal", "pedais", "palheta", "palhetas", "cabo", "cabos",
    "case", "cases", "capa", "capas", "bag", "encordoamento", "encordoamentos", "correia", "correias",
}
PREAMP_PATTERN = re.compile(r"pre[\s-]?amplificador")
# Colors live in English in `specs` ("Black") and in Portuguese in names ("Preto"); match either.
TOKEN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "preto": ("black",), "preta": ("black", "preto"), "branco": ("white",), "branca": ("white", "branco"),
    "vermelho": ("red",), "vermelha": ("red", "vermelho"), "azul": ("blue",), "verde": ("green",),
    "amarelo": ("yellow",), "amarela": ("yellow", "amarelo"), "aco": ("steel",),
}
# Connector words dropped from search queries, so "violão para iniciantes" doesn't require "para" in the product text.
STOPWORDS = {
    "de", "da", "do", "das", "dos", "para", "pra", "com", "sem", "em", "no", "na", "nos", "nas", "um", "uma",
    "uns", "umas", "os", "as", "que", "ou", "por", "tem", "voces", "quero", "algum", "alguma", "modelo", "modelos",
}
MAX_LIMIT = 20
SIMILAR_COUNT = 3


def _money(value: float) -> float:
    return round(float(value), 2)


def _category_name(store: StoreData, category_id: int) -> str:
    match = store.categories.loc[store.categories["category_id"] == category_id, "name"]
    return str(match.iloc[0]) if not match.empty else ""


def resolve_category(store: StoreData, category: str | int | None) -> int | None:
    """Turn a category id, name or customer word into a category id (None when unknown)."""
    if category is None or str(category).strip() == "":
        return None
    raw = str(category).strip()
    if raw.isdigit() and int(raw) in set(store.categories["category_id"]):
        return int(raw)
    folded = fold(raw)
    for row in store.categories.itertuples():
        if fold(row.name) == folded:
            return int(row.category_id)
    for token in tokens(raw):
        if token in CATEGORY_ALIASES:
            return CATEGORY_ALIASES[token]
    for row in store.categories.itertuples():
        if folded and folded in fold(row.name):
            return int(row.category_id)
    return None


def active_promotion(store: StoreData, product_id: int, price: float) -> dict[str, Any] | None:
    """The active promotion for a product, with the promotional price (best discount if several are active).

    Manual 6.2: promotions don't stack, and the promotional price is always shown with the original price and the
    discount percentage.
    """
    promos = store.promotions[
        (store.promotions["product_id"] == product_id) & (store.promotions["is_active"] == 1)
    ]
    if promos.empty:
        return None
    best = promos.sort_values("discount_percent", ascending=False).iloc[0]
    discount = float(best["discount_percent"])
    return {
        "promotion_name": str(best["description"]),
        "original_price_brl": _money(price),
        "discount_percent": discount,
        "promotional_price_brl": _money(price * (1 - discount / 100)),
    }


def _summary(store: StoreData, row: pd.Series) -> dict[str, Any]:
    product_id = int(row["product_id"])
    promo = active_promotion(store, product_id, float(row["price_brl"]))
    summary = {
        "product_id": product_id,
        "name": str(row["name"]),
        "category": _category_name(store, int(row["category_id"])),
        "price_brl": _money(row["price_brl"]),
        "price_today_brl": promo["promotional_price_brl"] if promo else _money(row["price_brl"]),
        "stock_quantity": int(row["stock_quantity"]),
        "status": str(row["status"]),
        "available_for_purchase": is_available_for_purchase(row),
        "active_promotion": promo,
    }
    if product_id in store.conflict_product_ids:
        summary["record_conflict"] = True
    return summary


def effective_price(store: StoreData, row: pd.Series) -> float:
    """What the customer pays today: the promotional price when a promotion is active, else the list price."""
    promo = active_promotion(store, int(row["product_id"]), float(row["price_brl"]))
    return promo["promotional_price_brl"] if promo else _money(row["price_brl"])


def _token_matches(token: str, haystack: str) -> bool:
    if token.isdigit():
        # Numbers match whole words only: "7" finds "7 Cordas" but not "RV-174".
        return token in re.findall(r"[a-z0-9]+", haystack)
    return token in haystack or any(alt in haystack for alt in TOKEN_SYNONYMS.get(token, ()))


def _haystack(store: StoreData, row: pd.Series) -> str:
    """Searchable text of a product. Descriptions of conflicting records are left out (assumption A6)."""
    product_id = int(row["product_id"])
    parts = [str(row["name"]), _category_name(store, int(row["category_id"]))]
    parts.extend(str(value) for value in store.specs.get(product_id, {}).values())
    if product_id not in store.conflict_product_ids:
        parts.append(str(row["description"]))
    return fold(" ".join(parts))


def list_categories(store: StoreData) -> dict[str, Any]:
    """All categories with how many products each has and how many can be bought now."""
    categories = []
    for row in store.categories.itertuples():
        in_category = store.products[store.products["category_id"] == row.category_id]
        available = int(sum(is_available_for_purchase(p) for _, p in in_category.iterrows()))
        categories.append({
            "category_id": int(row.category_id),
            "name": str(row.name),
            "description": str(row.description),
            "total_products": len(in_category),
            "available_products": available,
        })
    return {"status": "ok", "categories": categories}


def search_products(
    store: StoreData,
    query: str | None = None,
    category: str | int | None = None,
    max_price: float | None = None,
    min_price: float | None = None,
    only_available: bool = True,
    limit: int = 10,
) -> dict[str, Any]:
    """Search the catalog by words, category and price range, cheapest first."""
    products = store.products
    result: dict[str, Any] = {"status": "ok"}

    category_id = resolve_category(store, category)
    if category is not None and str(category).strip() and category_id is None:
        return {
            "status": "unknown_category",
            "message": f"No category matches {category!r}.",
            "known_categories": store.categories["name"].tolist(),
        }

    folded_query = fold(query or "")
    query_tokens = tokens(query or "")
    accessory_words = sorted(set(query_tokens) & ACCESSORY_TERMS)
    if accessory_words and not PREAMP_PATTERN.search(folded_query):
        return {
            "status": "out_of_scope_accessory",
            "message": (
                "The store sells musical instruments only, no accessories (strings, picks, cables, pedals, "
                "amplifiers, cases). Redirect politely (manual 7.1); don't invent partner stores."
            ),
            "accessory_terms": accessory_words,
        }
    # Category words inside the query ("violão nylon") become the category filter; the rest is searched as text.
    alias_ids = {CATEGORY_ALIASES[t] for t in query_tokens if t in CATEGORY_ALIASES}
    if category_id is None and len(alias_ids) == 1:
        category_id = alias_ids.pop()
    if category_id is not None:
        query_tokens = [t for t in query_tokens if t not in CATEGORY_ALIASES]
    meaningful = [t for t in query_tokens if t not in STOPWORDS]
    if meaningful:
        query_tokens = meaningful

    if category_id is not None:
        result["category"] = _category_name(store, category_id)
        products = products[products["category_id"] == category_id]
        if products.empty:
            result.update({
                "category_status": "empty_in_scope",
                "message": "The store sells this kind of instrument, but no models are listed right now.",
                "results": [],
                "total_matches": 0,
            })
            return result

    if not products.empty:
        products = products.assign(
            effective_price=products.apply(lambda row: effective_price(store, row), axis=1)
        )
    scope = products  # Category filter only: the pool for alternatives when nothing matches exactly.
    # Price bounds apply to what the customer pays today (promotional price when active).
    if min_price is not None:
        products = products[products["effective_price"] >= float(min_price)]
    if max_price is not None:
        products = products[products["effective_price"] <= float(max_price)]
    if query_tokens and not products.empty:
        products = products[
            products.apply(
                lambda row: all(_token_matches(t, _haystack(store, row)) for t in query_tokens), axis=1
            )
        ]

    matches = [row for _, row in products.sort_values(["effective_price", "product_id"]).iterrows()]
    available = [row for row in matches if is_available_for_purchase(row)]
    shown = available if only_available else matches
    limit = max(1, min(int(limit), MAX_LIMIT))

    result["results"] = [_summary(store, row) for row in shown[:limit]]
    result["total_matches"] = len(shown)
    if only_available and len(matches) > len(available):
        result["unavailable_matches"] = [
            {"product_id": int(r["product_id"]), "name": str(r["name"]), "status": str(r["status"]),
             "stock_quantity": int(r["stock_quantity"])}
            for r in matches if not is_available_for_purchase(r)
        ]
    if not shown:
        result["message"] = "No product matches these filters."
        if category_id is not None:
            alternatives, relaxed = _closest_alternatives(store, scope, query_tokens, min_price, max_price)
            if alternatives:
                result["no_exact_match"] = True
                result["relaxed_filters"] = relaxed
                result["alternatives"] = [_summary(store, row) for row in alternatives]
                result["message"] = (
                    "Nothing matches every filter. First say clearly what is missing (e.g. 'não temos "
                    "guitarras pretas'), then offer these available alternatives from the same category "
                    "with their real colors and prices."
                )
    return result


def _closest_alternatives(
    store: StoreData,
    scope: pd.DataFrame,
    query_tokens: list[str],
    min_price: float | None,
    max_price: float | None,
) -> tuple[list[pd.Series], list[str]]:
    """Available products in the same category, relaxing the descriptive words first and the price last."""
    pool = [row for _, row in scope.iterrows() if is_available_for_purchase(row)]
    if not pool:
        return [], []
    relaxed = []
    if query_tokens:
        relaxed.append("words: " + " ".join(query_tokens))

    def in_price(row: pd.Series) -> bool:
        price = float(row["effective_price"])
        return (min_price is None or price >= float(min_price)) and (
            max_price is None or price <= float(max_price)
        )

    within = [row for row in pool if in_price(row)]
    if within:
        within.sort(key=lambda r: (float(r["effective_price"]), int(r["product_id"])))
        return within[:SIMILAR_COUNT], relaxed
    if max_price is not None or min_price is not None:
        relaxed.append("price range")
    target = float(max_price) if max_price is not None else float(min_price or 0)
    pool.sort(key=lambda r: (abs(float(r["effective_price"]) - target), int(r["product_id"])))
    return pool[:SIMILAR_COUNT], relaxed


def _find_by_name(store: StoreData, product_name: str) -> tuple[list[pd.Series], bool]:
    """Best name matches and whether the best one is unambiguous."""
    wanted = tokens(product_name)
    if not wanted:
        return [], False
    # "takamine gd 20" should find "Takamine GD20": compare with spaces and punctuation removed.
    compact = "".join(wanted)
    compact_hits = [
        row for _, row in store.products.iterrows() if compact in "".join(tokens(row["name"]))
    ]
    if len(compact_hits) == 1:
        return compact_hits, True
    scored = []
    for _, row in store.products.iterrows():
        name_tokens = set(tokens(row["name"]))
        hits = sum(1 for t in wanted if t in name_tokens or any(n.startswith(t) for n in name_tokens))
        if hits:
            scored.append((hits / len(wanted), hits, row))
    if not scored:
        return [], False
    scored.sort(key=lambda item: (-item[0], -item[1], float(item[2]["price_brl"])))
    best_score = scored[0][0]
    top = [row for score, _, row in scored if score == best_score]
    # Candidates stay close to the best match, so a stray number doesn't pull in unrelated products.
    close = [row for score, _, row in scored if score >= max(best_score * 0.75, 0.5)]
    return close[:5], best_score == 1.0 and len(top) == 1


def _similar_available(store: StoreData, row: pd.Series) -> list[dict[str, Any]]:
    same_category = store.products[
        (store.products["category_id"] == row["category_id"])
        & (store.products["product_id"] != row["product_id"])
    ]
    candidates = [r for _, r in same_category.iterrows() if is_available_for_purchase(r)]
    candidates.sort(key=lambda r: abs(float(r["price_brl"]) - float(row["price_brl"])))
    return [_summary(store, r) for r in candidates[:SIMILAR_COUNT]]


def get_product_details(
    store: StoreData,
    product_id: int | None = None,
    product_name: str | None = None,
) -> dict[str, Any]:
    """Full details of one product, found by id or by name.

    Unavailable products come with similar available ones (manual 7.3). Ambiguous names return candidates so the
    agent can ask which one the customer means.
    """
    row = None
    if product_id is not None:
        match = store.products[store.products["product_id"] == int(product_id)]
        if not match.empty:
            row = match.iloc[0]
    elif product_name:
        candidates, unambiguous = _find_by_name(store, product_name)
        if candidates and unambiguous:
            row = candidates[0]
        elif candidates:
            return {
                "status": "ambiguous",
                "message": "More than one product matches; ask the customer which one.",
                "candidates": [_summary(store, r) for r in candidates],
            }
    else:
        return {"status": "error", "message": "Provide product_id or product_name."}

    if row is None:
        return {"status": "not_found", "message": "No product with this id or name in the catalog."}

    pid = int(row["product_id"])
    details = _summary(store, row)
    details["status_detail"] = {
        "active": "for sale",
        "discontinued": "no longer sold, even if units remain in the file",
        "coming_soon": "upcoming model, not yet for sale",
    }[str(row["status"])]
    details["specs"] = store.specs.get(pid, {})
    details["description"] = str(row["description"])
    if pid in store.conflict_product_ids:
        details["record_conflict_warning"] = (
            "The description contradicts the product name or specs. Trust the name and specs, "
            "and don't state brand or string/key count from the description."
        )
        details["conflict_reason"] = store.conflict_reasons.get(pid, "")
        details["authoritative_fields"] = ["name", "specs", "price_brl", "stock_quantity", "status"]
    inactive = store.promotions[
        (store.promotions["product_id"] == pid) & (store.promotions["is_active"] == 0)
    ]
    details["inactive_promotions"] = sorted(set(inactive["description"]))
    if not details["available_for_purchase"]:
        details["similar_available_products"] = _similar_available(store, row)
    return {"status": "ok", "product": details}


def list_active_promotions(
    store: StoreData,
    category: str | int | None = None,
    campaign_query: str | None = None,
) -> dict[str, Any]:
    """Promotions running now, with promotional prices. Reports clearly when an asked-for campaign is over."""
    promos = store.promotions.merge(store.products, on="product_id", suffixes=("", "_product"))
    category_id = resolve_category(store, category)
    if category_id is not None:
        promos = promos[promos["category_id"] == category_id]

    result: dict[str, Any] = {
        "status": "ok",
        "pix_discount_applicable": False,
        "pix_rule": "Promotions don't stack: the 5% PIX discount does not apply to promotional prices (manual 6.2).",
    }
    if campaign_query:
        wanted = fold(campaign_query)
        matching = promos[promos["description"].map(lambda d: wanted in fold(d))]
        active_matching = matching[matching["is_active"] == 1]
        result["campaign_query"] = campaign_query
        result["campaign_active"] = not active_matching.empty
        if active_matching.empty:
            result["matching_inactive_campaigns"] = sorted(set(matching["description"]))
            result["message"] = (
                "No active promotion matches this campaign; say so and give current prices. "
                "Never promise an inactive discount (manual 7.3)."
            )
        else:
            promos = active_matching

    active = promos[promos["is_active"] == 1]
    result["active_promotions"] = [
        {
            "product_id": int(row.product_id),
            "name": str(row.name),
            "category": _category_name(store, int(row.category_id)),
            "promotion_name": str(row.description),
            "original_price_brl": _money(row.price_brl),
            "discount_percent": float(row.discount_percent),
            "promotional_price_brl": _money(row.price_brl * (1 - row.discount_percent / 100)),
            "stock_quantity": int(row.stock_quantity),
            "available_for_purchase": is_available_for_purchase(
                {"status": row.status, "stock_quantity": row.stock_quantity}
            ),
        }
        for row in active.sort_values("discount_percent", ascending=False).itertuples()
    ]
    return result
