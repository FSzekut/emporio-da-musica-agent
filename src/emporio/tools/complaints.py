"""Complaint registration (Spec FR5, assumption A5): an append-only JSONL file stands in for the store's system."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from emporio.tools.policies import get_opening_hours_status

COMPLAINTS_FILE = "complaints.jsonl"
SLA = "24 business hours"  # manual 7.3


def register_complaint(
    outputs_dir: Path,
    now: datetime,
    summary: str,
    customer_name: str | None = None,
    contact: str | None = None,
    order_id: int | None = None,
) -> dict[str, Any]:
    """Record a complaint and return its protocol number and the reply deadline to tell the customer."""
    summary = (summary or "").strip()
    if not summary:
        return {"status": "error", "message": "Describe the complaint before registering it."}
    complaint_id = f"REC-{now:%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"
    record = {
        "complaint_id": complaint_id,
        "created_at_utc": now.astimezone(UTC).isoformat(timespec="seconds"),
        "summary": summary,
        "customer_name": (customer_name or "").strip() or None,
        "contact": (contact or "").strip() or None,
        "order_id": order_id,
    }
    outputs_dir.mkdir(parents=True, exist_ok=True)
    with (outputs_dir / COMPLAINTS_FILE).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    result: dict[str, Any] = {"status": "registered", "complaint_id": complaint_id, "reply_within": SLA}
    hours = get_opening_hours_status(now)
    if not hours["is_open"]:
        result["handoff_note"] = f"The team is offline now; next opening: {hours.get('next_opening')}."
    return result
