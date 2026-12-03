"""Text helpers shared by the validator and the tools."""

from __future__ import annotations

import re
import unicodedata


def fold(text: str) -> str:
    """Lowercase and strip accents, for tolerant matching ("Violão" -> "violao")."""
    normalized = unicodedata.normalize("NFKD", str(text))
    return "".join(ch for ch in normalized if not unicodedata.combining(ch)).lower()


def tokens(text: str) -> list[str]:
    """Folded alphanumeric tokens of at least two characters."""
    return [token for token in re.findall(r"[a-z0-9]+", fold(text)) if len(token) >= 2]
