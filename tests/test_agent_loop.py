"""Offline tests for the agent loop, with a scripted fake Anthropic client (no network)."""

from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from emporio.agent.core import REFUSAL_REPLY, ROUND_CAP_NOTE, CustomerAgent
from emporio.agent.prompt import RULES, build_dynamic_context
from emporio.config import Settings
from emporio.data import load_store
from emporio.data.loader import CSV_FILES, POLICY_FILE
from emporio.tools.registry import TOOL_SCHEMAS, ToolContext, dispatch

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
pytestmark = pytest.mark.skipif(
    not all((DATA_DIR / n).is_file() for n in [*CSV_FILES.values(), POLICY_FILE]),
    reason="challenge files not in data/ (see data/README.md)",
)
TZ = ZoneInfo("America/Campo_Grande")


def text(value: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=value)


def tool_use(block_id: str, name: str, arguments: dict) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=block_id, name=name, input=arguments)


def response(content: list, stop_reason: str, cache_read: int = 0) -> SimpleNamespace:
    usage = SimpleNamespace(
        input_tokens=100, output_tokens=20, cache_read_input_tokens=cache_read, cache_creation_input_tokens=0
    )
    return SimpleNamespace(content=content, stop_reason=stop_reason, usage=usage)


class FakeMessages:
    def __init__(self, script: list) -> None:
        self.script = list(script)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        return self.script.pop(0)


class FakeClient:
    def __init__(self, script: list) -> None:
        self.messages = FakeMessages(script)
        self.beta = SimpleNamespace(messages=self.messages)


@pytest.fixture(scope="module")
def store():
    return load_store(DATA_DIR)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        anthropic_api_key="test",
        anthropic_model="claude-sonnet-5-5",
        data_dir=DATA_DIR,
        outputs_dir=tmp_path / "outputs",
        store_now=datetime(2026, 12, 3, 10, 0, tzinfo=TZ),
        max_tool_rounds=3,
    )


def test_tool_round_then_answer(store, settings) -> None:
    client = FakeClient([
        response([text("Vou verificar."), tool_use("t1", "get_product_details", {"product_name": "Takamine GD20"})],
                 "tool_use"),
        response([text("O Takamine GD20 custa R$ 2.199,00.")], "end_turn"),
    ])
    agent = CustomerAgent(store, settings, client=client)
    turn = agent.send("Quanto custa o Takamine GD20?")

    assert turn.text == "O Takamine GD20 custa R$ 2.199,00."
    assert turn.rounds == 2
    assert [c.name for c in turn.tool_calls] == ["get_product_details"]
    assert turn.tool_calls[0].output["product"]["price_brl"] == 2199.0
    second_call_messages = client.messages.calls[1]["messages"]
    tool_result = second_call_messages[-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "t1"
    assert json.loads(tool_result["content"])["product"]["stock_quantity"] == 5


def test_parallel_tool_results_go_back_in_one_message(store, settings) -> None:
    client = FakeClient([
        response([tool_use("a", "list_categories", {}), tool_use("b", "list_active_promotions", {})], "tool_use"),
        response([text("Pronto.")], "end_turn"),
    ])
    CustomerAgent(store, settings, client=client).send("O que vocês têm em promoção?")
    last = client.messages.calls[1]["messages"][-1]
    assert last["role"] == "user"
    assert [part["tool_use_id"] for part in last["content"]] == ["a", "b"]


def test_history_is_kept_for_follow_ups(store, settings) -> None:
    client = FakeClient([response([text("Oi!")], "end_turn"), response([text("Claro.")], "end_turn")])
    agent = CustomerAgent(store, settings, client=client)
    agent.send("Oi")
    agent.send("E o segundo?")
    roles = [m["role"] for m in client.messages.calls[1]["messages"]]
    assert roles == ["user", "assistant", "user"]
    agent.reset()
    assert agent.messages == []


def test_round_cap_forces_a_final_answer(store, settings) -> None:
    loop = [response([tool_use(f"t{i}", "list_categories", {})], "tool_use") for i in range(3)]
    client = FakeClient([*loop, response([text("Resumo final.")], "end_turn")])
    turn = CustomerAgent(store, settings, client=client).send("Me mostra tudo")

    assert turn.hit_round_cap is True
    assert turn.text == "Resumo final."
    final_call = client.messages.calls[-1]
    assert final_call["tool_choice"] == {"type": "none"}
    assert final_call["messages"][-1]["content"][-1] == {"type": "text", "text": ROUND_CAP_NOTE}
    assert all(c["tool_choice"] == {"type": "auto"} for c in client.messages.calls[:-1])


def test_refusal_gets_a_polite_reply(store, settings) -> None:
    client = FakeClient([response([], "refusal")])
    agent = CustomerAgent(store, settings, client=client)
    turn = agent.send("...")
    assert turn.text == REFUSAL_REPLY
    assert agent.messages[-1]["role"] == "assistant"


def test_truncated_answer_is_flagged(store, settings) -> None:
    client = FakeClient([response([text("Uma resposta longa")], "max_tokens")])
    turn = CustomerAgent(store, settings, client=client).send("Conta tudo")
    assert turn.text.startswith("Uma resposta longa")
    assert "cortada" in turn.text


def test_request_shape_and_cache_layout(store, settings) -> None:
    client = FakeClient([response([text("Oi!")], "end_turn", cache_read=8000)])
    turn = CustomerAgent(store, settings, client=client).send("Oi")
    call = client.messages.calls[0]

    assert call["model"] == "claude-sonnet-5-5"
    assert call["betas"] == ["server-side-fallback-2026-07-01"]
    assert call["fallbacks"] == "default"
    assert call["output_config"] == {"effort": "medium"}
    assert "thinking" not in call  # adaptive thinking by default
    static, dynamic = call["system"]
    assert static["cache_control"] == {"type": "ephemeral"}
    assert static["text"].startswith(RULES[:40]) and "Direito de Arrependimento" in static["text"]
    assert "cache_control" not in dynamic
    assert "2026-12-03" in dynamic["text"]
    assert [t["name"] for t in call["tools"]] == [t["name"] for t in TOOL_SCHEMAS]
    assert turn.usage.cache_read_input_tokens == 8000


def test_static_prompt_has_no_volatile_content(store, settings, tmp_path) -> None:
    later = Settings(**{**settings.__dict__, "store_now": datetime(2026, 12, 6, 15, 0, tzinfo=TZ)})
    first = FakeClient([response([text("a")], "end_turn")])
    second = FakeClient([response([text("b")], "end_turn")])
    CustomerAgent(store, settings, client=first).send("Oi")
    CustomerAgent(store, later, client=second).send("Oi")
    assert first.messages.calls[0]["system"][0] == second.messages.calls[0]["system"][0]
    assert first.messages.calls[0]["system"][1] != second.messages.calls[0]["system"][1]


def test_without_fallback_uses_plain_endpoint(store, settings) -> None:
    plain = Settings(**{**settings.__dict__, "refusal_fallback": False})
    client = FakeClient([response([text("Oi!")], "end_turn")])
    CustomerAgent(store, plain, client=client).send("Oi")
    assert "betas" not in client.messages.calls[0] and "fallbacks" not in client.messages.calls[0]


def test_dynamic_context_out_of_hours(settings) -> None:
    sunday = Settings(**{**settings.__dict__, "store_now": datetime(2026, 12, 6, 11, 0, tzinfo=TZ)})
    context = build_dynamic_context(sunday)
    assert "Store open now: no" in context
    assert "segunda-feira, 2026-12-07, 09:00" in context


# --- Dispatcher ---


def test_dispatch_tolerates_name_case_and_rejects_unknowns(store, settings) -> None:
    ctx = ToolContext(store, settings)
    assert dispatch(ctx, "Search_Products", {"query": "takamine"}).is_error is False
    unknown = dispatch(ctx, "delete_everything", {})
    assert unknown.is_error and "Unknown tool" in unknown.output["error"]
    bad_arg = dispatch(ctx, "search_products", {"colour": "black"})
    assert bad_arg.is_error and "colour" in bad_arg.output["error"]


def test_dispatch_turns_exceptions_into_errors(store, settings) -> None:
    ctx = ToolContext(store, settings)
    outcome = dispatch(ctx, "calculate_purchase_conditions", {"product_id": "not-a-number"})
    assert outcome.is_error is True
    assert "ValueError" in outcome.output["error"]


def test_dispatch_order_and_complaint_use_settings(store, settings) -> None:
    ctx = ToolContext(store, settings)
    order = dispatch(ctx, "get_order_status", {"order_id": "4", "email_or_phone": "lucas.mendes@jmail.com"})
    assert order.output["verified"] is True
    assert order.output["return_and_warranty"]["reference_date"] == "2026-12-03"
    complaint = dispatch(ctx, "register_complaint", {"summary": "Chegou riscado", "order_id": 4})
    assert complaint.output["status"] == "registered"
    assert (settings.outputs_dir / "complaints.jsonl").is_file()


def test_failed_verifications_lock_the_order_tool(store, settings) -> None:
    ctx = ToolContext(store, settings)
    for left in (2, 1, 0):
        outcome = dispatch(ctx, "get_order_status", {"order_id": "10", "email_or_phone": "guess@x.com"})
        assert outcome.output["verified"] is False and outcome.output["attempts_left"] == left
    locked = dispatch(ctx, "get_order_status", {"order_id": "10", "email_or_phone": "bruno.martins@jmail.com"})
    assert locked.output.get("locked") is True  # even the right e-mail is refused once locked
    assert "8732" not in locked.as_content()


def test_missing_data_does_not_count_as_a_failed_attempt(store, settings) -> None:
    ctx = ToolContext(store, settings)
    for _ in range(5):
        dispatch(ctx, "get_order_status", {"order_id": "10"})
    assert ctx.session.failed_verifications == 0
    assert dispatch(ctx, "get_order_status", {"order_id": "10", "email_or_phone": "bruno.martins@jmail.com"}
                    ).output["verified"] is True


def test_invalid_order_number_is_not_a_failed_attempt(store, settings) -> None:
    ctx = ToolContext(store, settings)
    for _ in range(5):
        outcome = dispatch(ctx, "get_order_status", {"order_id": "abc", "email_or_phone": "x@y.com"})
        assert outcome.output["reason"] == "missing_or_invalid_input"
    assert ctx.session.failed_verifications == 0


def test_new_conversation_resets_the_lock(store, settings) -> None:
    agent = CustomerAgent(store, settings, client=FakeClient([]))
    agent.context.session.failed_verifications = 3
    agent.reset()
    assert agent.context.session.failed_verifications == 0


def test_tool_results_are_compact_json(store, settings) -> None:
    content = dispatch(ToolContext(store, settings), "list_categories", {}).as_content()
    assert ", " not in content.split('"description"')[0] and '":' in content
