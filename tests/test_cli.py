"""Tests for the command-line chat and the data audit."""

from __future__ import annotations

from pathlib import Path

import pytest

from emporio.agent.core import AgentTurn, ToolCallTrace
from emporio.cli import audit_report, chat, main
from emporio.config import Settings
from emporio.data import load_store
from emporio.data.loader import CSV_FILES, POLICY_FILE

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
HAS_DATA = all((DATA_DIR / n).is_file() for n in [*CSV_FILES.values(), POLICY_FILE])
needs_data = pytest.mark.skipif(not HAS_DATA, reason="challenge files not in data/ (see data/README.md)")


def settings_for(data_dir: Path, tmp_path: Path, api_key: str | None = "test") -> Settings:
    return Settings(anthropic_api_key=api_key, anthropic_model="claude-sonnet-5-5", data_dir=data_dir,
                    outputs_dir=tmp_path / "outputs")


class FakeAgent:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.resets = 0

    def send(self, message: str) -> AgentTurn:
        self.sent.append(message)
        turn = AgentTurn(user_message=message, text=f"resposta para: {message}", stop_reason="end_turn", rounds=2)
        turn.tool_calls.append(ToolCallTrace("search_products", {"query": "x"}, {}, False))
        return turn

    def reset(self) -> None:
        self.resets += 1


def scripted(lines: list[str]):
    pending = list(lines)

    def read(_prompt: str) -> str:
        if not pending:
            raise EOFError
        return pending.pop(0)

    return read


@needs_data
def test_audit_mode_needs_no_api_key(tmp_path: Path) -> None:
    output: list[str] = []
    code = main(["--audit"], write=output.append, settings=settings_for(DATA_DIR, tmp_path, api_key=None))
    assert code == 0
    report = "\n".join(output)
    assert "65 products (61 available to buy)" in report
    assert "PRODUCT_RECORD_CONFLICT" in report and "EMPTY_CATEGORY" in report


def test_missing_data_is_explained(tmp_path: Path) -> None:
    output: list[str] = []
    code = main(["--audit"], write=output.append, settings=settings_for(tmp_path / "nowhere", tmp_path))
    assert code == 1
    assert "data/README.md" in "\n".join(output)


@needs_data
def test_chat_requires_an_api_key(tmp_path: Path) -> None:
    output: list[str] = []
    code = main([], write=output.append, settings=settings_for(DATA_DIR, tmp_path, api_key=None))
    assert code == 1
    assert "ANTHROPIC_API_KEY" in output[-1]


@needs_data
def test_chat_commands(tmp_path: Path) -> None:
    store = load_store(DATA_DIR)
    agent, output = FakeAgent(), []
    chat(agent, store, scripted(["Oi", "/debug", "Tem violão?", "/limpar", "/audit", "   ", "/sair", "nunca"]),
         output.append)
    text = "\n".join(output)
    assert agent.sent == ["Oi", "Tem violão?"]
    assert agent.resets == 1
    assert "resposta para: Oi" in text
    assert "[debug] tool search_products" in text  # debug only after /debug
    assert text.count("[debug] rounds=") == 1
    assert "Data audit" in text
    assert output[-1] == "Até logo!"


@needs_data
def test_chat_survives_errors_and_end_of_input(tmp_path: Path) -> None:
    store = load_store(DATA_DIR)

    class Broken(FakeAgent):
        def send(self, message: str) -> AgentTurn:
            raise ConnectionError("offline")

    output: list[str] = []
    chat(Broken(), store, scripted(["Oi"]), output.append)
    assert any("problema técnico (ConnectionError)" in line for line in output)
    assert output[-1].strip() == "Até logo!"


@needs_data
def test_main_starts_chat_with_factory(tmp_path: Path) -> None:
    agent, output = FakeAgent(), []
    code = main([], read=scripted(["Oi", "/sair"]), write=output.append,
                agent_factory=lambda store, settings: agent, settings=settings_for(DATA_DIR, tmp_path))
    assert code == 0
    assert agent.sent == ["Oi"]


@needs_data
def test_audit_report_counts() -> None:
    report = audit_report(load_store(DATA_DIR))
    assert "4 active" in report and "8 pages" in report
