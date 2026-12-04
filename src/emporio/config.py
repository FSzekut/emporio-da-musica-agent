"""Environment-based configuration for the Empório da Música agent."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_TIMEZONE = "America/Campo_Grande"
DEFAULT_MAX_TOOL_ROUNDS = 8
DEFAULT_EFFORT = "medium"
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
# Campo Grande (MS) is permanently UTC-4 (Brazil ended DST in 2019).
_FALLBACK_CAMPO_GRANDE_TZ = timezone(timedelta(hours=-4), name=DEFAULT_TIMEZONE)


def get_project_root() -> Path:
    """Return the repository root directory (parent of `src/`)."""
    return Path(__file__).resolve().parents[2]


def resolve_store_timezone(tz_name: str = DEFAULT_TIMEZONE) -> tzinfo:
    """Resolve the store IANA timezone, falling back to fixed UTC-4 if tzdata is missing."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name == DEFAULT_TIMEZONE:
            return _FALLBACK_CAMPO_GRANDE_TZ
        raise


@dataclass(frozen=True)
class Settings:
    """Runtime settings for data loading, business rules, and the Anthropic client."""

    anthropic_api_key: str | None
    anthropic_model: str
    data_dir: Path
    outputs_dir: Path
    store_today: date | None = None
    store_now: datetime | None = None
    max_tool_rounds: int = DEFAULT_MAX_TOOL_ROUNDS
    timezone_name: str = DEFAULT_TIMEZONE
    anthropic_effort: str = DEFAULT_EFFORT
    refusal_fallback: bool = True

    def get_timezone(self) -> tzinfo:
        return resolve_store_timezone(self.timezone_name)

    def get_now(self) -> datetime:
        """Return the current local timestamp in the store's timezone (or `STORE_NOW`)."""
        tz = self.get_timezone()
        if self.store_now is not None:
            return self.store_now.astimezone(tz)
        return datetime.now(tz)

    def get_today(self) -> date:
        """Return the reference date for return/warranty calculations (Spec A1)."""
        if self.store_today is not None:
            return self.store_today
        return self.get_now().date()


def _parse_optional_date(raw: str | None, var_name: str) -> date | None:
    if raw is None or not raw.strip():
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{var_name} must be an ISO date (YYYY-MM-DD), got: {raw!r}") from exc


def _parse_optional_datetime(
    raw: str | None,
    var_name: str,
    tz: tzinfo,
) -> datetime | None:
    if raw is None or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{var_name} must be an ISO-8601 timestamp, got: {raw!r}") from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def _parse_positive_int(raw: str | None, var_name: str, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{var_name} must be a positive integer, got: {raw!r}") from exc
    if value < 1:
        raise ValueError(f"{var_name} must be >= 1, got: {value}")
    return value


def _parse_effort(raw: str | None) -> str:
    if raw is None or not raw.strip():
        return DEFAULT_EFFORT
    value = raw.strip().lower()
    if value not in EFFORT_LEVELS:
        raise ValueError(f"ANTHROPIC_EFFORT must be one of {EFFORT_LEVELS}, got: {raw!r}")
    return value


def _parse_bool(raw: str | None, var_name: str, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{var_name} must be true or false, got: {raw!r}")


def _resolve_path(raw: str | None, default: Path, base_dir: Path) -> Path:
    if raw is None or not raw.strip():
        return default
    candidate = Path(raw.strip())
    if candidate.is_absolute():
        return candidate
    return (base_dir / candidate).resolve()


def load_settings(
    env: Mapping[str, str] | None = None,
    *,
    load_dotenv_file: bool = True,
    project_root: Path | None = None,
) -> Settings:
    """Build `Settings` from environment variables (and optionally a local `.env` file)."""
    root = project_root.resolve() if project_root is not None else get_project_root()

    if env is None and load_dotenv_file:
        try:
            from dotenv import load_dotenv
        except ImportError:
            pass
        else:
            load_dotenv(root / ".env", override=False)

    source: Mapping[str, str] = os.environ if env is None else env
    tz = resolve_store_timezone(DEFAULT_TIMEZONE)

    api_key = source.get("ANTHROPIC_API_KEY")
    api_key_clean = api_key.strip() if api_key and api_key.strip() else None

    model_raw = source.get("ANTHROPIC_MODEL")
    model = model_raw.strip() if model_raw and model_raw.strip() else DEFAULT_MODEL

    data_dir = _resolve_path(source.get("DATA_DIR"), root / "data", root)
    outputs_dir = _resolve_path(source.get("OUTPUTS_DIR"), root / "outputs", root)
    store_today = _parse_optional_date(source.get("STORE_TODAY"), "STORE_TODAY")
    store_now = _parse_optional_datetime(source.get("STORE_NOW"), "STORE_NOW", tz)
    max_tool_rounds = _parse_positive_int(
        source.get("MAX_TOOL_ROUNDS"),
        "MAX_TOOL_ROUNDS",
        DEFAULT_MAX_TOOL_ROUNDS,
    )

    effort = _parse_effort(source.get("ANTHROPIC_EFFORT"))
    refusal_fallback = _parse_bool(source.get("REFUSAL_FALLBACK"), "REFUSAL_FALLBACK", True)

    return Settings(
        anthropic_api_key=api_key_clean,
        anthropic_model=model,
        data_dir=data_dir,
        outputs_dir=outputs_dir,
        store_today=store_today,
        store_now=store_now,
        max_tool_rounds=max_tool_rounds,
        anthropic_effort=effort,
        refusal_fallback=refusal_fallback,
    )
