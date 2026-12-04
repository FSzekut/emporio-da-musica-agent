"""The agent loop: Claude decides which tools to call, Python runs them, until a final answer (plan 3.4).

A manual loop instead of the SDK's beta tool runner, because each turn records a full trace (tool calls, outputs,
usage) for the CLI debug view and the evaluation suite, the number of tool rounds is capped, and the client can be
replaced by a fake in tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from emporio.agent.prompt import build_system_blocks
from emporio.config import Settings
from emporio.data.store import StoreData
from emporio.tools.registry import TOOL_SCHEMAS, SessionState, ToolContext, dispatch

MAX_TOKENS = 16000  # non-streaming; leaves room for thinking plus the reply
FALLBACK_BETA = "server-side-fallback-2026-07-01"
REFUSAL_REPLY = (
    "Desculpe, não consigo ajudar com esse pedido por aqui. Posso ajudar com instrumentos, pedidos, "
    "pagamentos ou nossas políticas?"
)
ROUND_CAP_NOTE = "Tool-round limit reached for this message. Answer now with what you have, without calling tools."
TRUNCATED_NOTE = "\n\n(Minha resposta ficou longa demais e foi cortada. Quer que eu continue?)"


@dataclass
class ToolCallTrace:
    name: str
    arguments: dict[str, Any]
    output: dict[str, Any]
    is_error: bool


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    def add(self, usage: Any) -> None:
        self.input_tokens += getattr(usage, "input_tokens", 0) or 0
        self.output_tokens += getattr(usage, "output_tokens", 0) or 0
        self.cache_read_input_tokens += getattr(usage, "cache_read_input_tokens", 0) or 0
        self.cache_creation_input_tokens += getattr(usage, "cache_creation_input_tokens", 0) or 0


@dataclass
class AgentTurn:
    """Everything that happened while answering one customer message."""

    user_message: str
    text: str = ""
    tool_calls: list[ToolCallTrace] = field(default_factory=list)
    stop_reason: str | None = None
    rounds: int = 0
    hit_round_cap: bool = False
    usage: Usage = field(default_factory=Usage)


def _text_of(content: list[Any]) -> str:
    return "\n".join(block.text for block in content if getattr(block, "type", None) == "text").strip()


class CustomerAgent:
    """One customer conversation. Keeps the message history for follow-up questions (FR9)."""

    def __init__(self, store: StoreData, settings: Settings, client: Any | None = None) -> None:
        self.store = store
        self.settings = settings
        self.context = ToolContext(store, settings)
        if client is None:
            import anthropic

            client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        self.client = client
        self.messages: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.messages = []
        self.context = ToolContext(self.store, self.settings, SessionState())

    def _request(self, allow_tools: bool) -> Any:
        params: dict[str, Any] = {
            "model": self.settings.anthropic_model,
            "max_tokens": MAX_TOKENS,
            "system": build_system_blocks(self.store, self.settings),
            "tools": TOOL_SCHEMAS,
            "tool_choice": {"type": "auto" if allow_tools else "none"},
            "output_config": {"effort": self.settings.anthropic_effort},
            "messages": self.messages,
        }
        if self.settings.refusal_fallback:
            # Re-runs some safety declines on the fallback model inside the same call (server-side, beta).
            return self.client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **params)
        return self.client.messages.create(**params)

    def send(self, user_message: str) -> AgentTurn:
        """Answer one customer message, running as many tool rounds as needed (up to the cap)."""
        turn = AgentTurn(user_message=user_message)
        self.messages.append({"role": "user", "content": user_message})

        allow_tools = True
        while True:
            response = self._request(allow_tools)
            turn.rounds += 1
            turn.usage.add(response.usage)
            turn.stop_reason = response.stop_reason
            # The assistant turn goes back unchanged, thinking blocks included.
            content = list(response.content)

            if response.stop_reason == "refusal":
                self.messages.append({"role": "assistant", "content": [{"type": "text", "text": REFUSAL_REPLY}]})
                turn.text = REFUSAL_REPLY
                return turn

            self.messages.append({"role": "assistant", "content": content})

            if response.stop_reason == "pause_turn":
                continue
            if response.stop_reason != "tool_use":
                turn.text = _text_of(content)
                if response.stop_reason == "max_tokens":
                    turn.text += TRUNCATED_NOTE
                return turn

            results = []
            for block in content:
                if getattr(block, "type", None) != "tool_use":
                    continue
                outcome = dispatch(self.context, block.name, block.input)
                turn.tool_calls.append(ToolCallTrace(outcome.name, outcome.arguments, outcome.output, outcome.is_error))
                result = {"type": "tool_result", "tool_use_id": block.id, "content": outcome.as_content()}
                if outcome.is_error:
                    result["is_error"] = True
                results.append(result)

            if turn.rounds >= self.settings.max_tool_rounds:
                turn.hit_round_cap = True
                allow_tools = False
                results.append({"type": "text", "text": ROUND_CAP_NOTE})
            # All results of one round go back in a single user message.
            self.messages.append({"role": "user", "content": results})
