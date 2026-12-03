"""Load the challenge CSVs and the policy manual, then validate them into `StoreData`."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from emporio.data.store import DataValidationError, StoreData
from emporio.data.validator import build_store

CSV_FILES: dict[str, str] = {
    "categories": "desafio_tecnico_ai_eng - categories.csv",
    "customers": "desafio_tecnico_ai_eng - customers.csv",
    "order_items": "desafio_tecnico_ai_eng - order_items.csv",
    "orders": "desafio_tecnico_ai_eng - orders.csv",
    "products": "desafio_tecnico_ai_eng - products.csv",
    "promotions": "desafio_tecnico_ai_eng - promotions.csv",
}
POLICY_FILE = "políticas_da_loja.pdf"


def read_csv_tables(data_dir: Path) -> dict[str, pd.DataFrame]:
    """Read the six CSVs as text columns, keeping empty cells as empty strings (not NaN)."""
    missing = [name for name in CSV_FILES.values() if not (data_dir / name).is_file()]
    if missing:
        raise DataValidationError([f"Missing challenge file in {data_dir}: {name}" for name in missing])
    return {
        table: pd.read_csv(data_dir / filename, dtype=str, keep_default_na=False, encoding="utf-8")
        for table, filename in CSV_FILES.items()
    }


def extract_policy_text(pdf_path: Path) -> str:
    """Extract the manual's text page by page, tagging each page so answers can cite it."""
    if not pdf_path.is_file():
        raise DataValidationError([f"Missing challenge file: {pdf_path.name}"])
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    pages = []
    for number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"--- Página {number} ---\n{text}")
    return "\n\n".join(pages)


def load_store(data_dir: Path) -> StoreData:
    """Load and validate everything the agent needs. Raises `DataValidationError` on hard failures."""
    tables = read_csv_tables(data_dir)
    policy_text = extract_policy_text(data_dir / POLICY_FILE)
    return build_store(tables, policy_text)
