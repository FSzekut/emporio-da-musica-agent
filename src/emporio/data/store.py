"""Validated store data container and the data-quality report models."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import pandas as pd


class DataValidationError(Exception):
    """Raised at startup when the challenge files break a hard validation (Spec 5.1)."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        details = "\n".join(f"- {problem}" for problem in self.problems)
        super().__init__(f"Store data failed {len(self.problems)} validation check(s):\n{details}")


@dataclass(frozen=True)
class DataWarning:
    """A non-blocking data-quality finding (Spec 5.2)."""

    code: str
    message: str
    ids: tuple[Any, ...] = ()


@dataclass
class AuditReport:
    """All soft-quality warnings found when loading the data."""

    warnings: list[DataWarning] = field(default_factory=list)

    def codes(self) -> set[str]:
        return {warning.code for warning in self.warnings}

    def ids_for(self, code: str) -> set[Any]:
        found: set[Any] = set()
        for warning in self.warnings:
            if warning.code == code:
                found.update(warning.ids)
        return found

    def summary_lines(self) -> list[str]:
        if not self.warnings:
            return ["No data-quality warnings."]
        return [f"[{warning.code}] {warning.message}" for warning in self.warnings]


def is_available_for_purchase(product: Mapping[str, Any] | pd.Series) -> bool:
    """A product can be bought only when it is active and in stock (Spec 5.3, assumption A7)."""
    return product["status"] == "active" and int(product["stock_quantity"]) > 0


@dataclass
class StoreData:
    """Typed, validated store tables plus the policy manual text."""

    categories: pd.DataFrame
    products: pd.DataFrame
    customers: pd.DataFrame
    orders: pd.DataFrame
    order_items: pd.DataFrame
    promotions: pd.DataFrame
    policy_text: str
    specs: dict[int, dict[str, Any]]
    conflict_product_ids: frozenset[int]
    audit: AuditReport
    conflict_reasons: dict[int, str] = field(default_factory=dict)
