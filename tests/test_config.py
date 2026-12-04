"""Unit tests for environment configuration loading."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from emporio.config import DEFAULT_MAX_TOOL_ROUNDS, DEFAULT_MODEL, load_settings


def test_load_settings_defaults(tmp_path: Path) -> None:
    settings = load_settings(env={}, load_dotenv_file=False, project_root=tmp_path)

    assert settings.anthropic_api_key is None
    assert settings.anthropic_model == DEFAULT_MODEL
    assert settings.data_dir == tmp_path / "data"
    assert settings.outputs_dir == tmp_path / "outputs"
    assert settings.store_today is None
    assert settings.store_now is None
    assert settings.max_tool_rounds == DEFAULT_MAX_TOOL_ROUNDS


def test_load_settings_overrides(tmp_path: Path) -> None:
    env = {
        "ANTHROPIC_API_KEY": "  sk-ant-test  ",
        "ANTHROPIC_MODEL": "claude-haiku-5-5",
        "DATA_DIR": "custom_data",
        "OUTPUTS_DIR": str(tmp_path / "out"),
        "STORE_TODAY": "2026-03-01",
        "STORE_NOW": "2026-03-01T10:30:00",
        "MAX_TOOL_ROUNDS": "5",
    }
    settings = load_settings(env=env, load_dotenv_file=False, project_root=tmp_path)

    assert settings.anthropic_api_key == "sk-ant-test"
    assert settings.anthropic_model == "claude-haiku-5-5"
    assert settings.data_dir == (tmp_path / "custom_data").resolve()
    assert settings.outputs_dir == (tmp_path / "out").resolve()
    assert settings.store_today == date(2026, 3, 1)
    assert settings.get_today() == date(2026, 3, 1)
    assert settings.get_now().hour == 10
    assert settings.get_now().minute == 30
    assert settings.max_tool_rounds == 5


def test_store_today_falls_back_to_store_now_date(tmp_path: Path) -> None:
    env = {"STORE_NOW": "2026-02-20T14:00:00-04:00"}
    settings = load_settings(env=env, load_dotenv_file=False, project_root=tmp_path)

    assert settings.store_today is None
    assert settings.get_today() == date(2026, 2, 20)
    assert isinstance(settings.get_now(), datetime)


@pytest.mark.parametrize(
    ("var_name", "bad_value"),
    [
        ("STORE_TODAY", "03-01-2026"),
        ("STORE_NOW", "not-a-timestamp"),
        ("MAX_TOOL_ROUNDS", "0"),
        ("MAX_TOOL_ROUNDS", "abc"),
        ("ANTHROPIC_EFFORT", "turbo"),
        ("REFUSAL_FALLBACK", "maybe"),
    ],
)
def test_load_settings_rejects_invalid_values(
    tmp_path: Path,
    var_name: str,
    bad_value: str,
) -> None:
    with pytest.raises(ValueError, match=var_name):
        load_settings(env={var_name: bad_value}, load_dotenv_file=False, project_root=tmp_path)


def test_effort_and_fallback_settings(tmp_path: Path) -> None:
    defaults = load_settings(env={}, load_dotenv_file=False, project_root=tmp_path)
    assert defaults.anthropic_effort == "medium"
    assert defaults.refusal_fallback is True
    custom = load_settings(
        env={"ANTHROPIC_EFFORT": "LOW", "REFUSAL_FALLBACK": "false"},
        load_dotenv_file=False,
        project_root=tmp_path,
    )
    assert custom.anthropic_effort == "low"
    assert custom.refusal_fallback is False
