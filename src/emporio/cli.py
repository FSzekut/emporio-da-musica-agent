"""Command-line chat with the store's agent, plus a data audit that needs no API key (plan 3.5)."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from emporio.config import Settings, load_settings
from emporio.data import DataValidationError, StoreData, load_store

GREETING = (
    "Empório da Música · assistente virtual\n"
    "Comandos: /sair para encerrar, /limpar para nova conversa, /audit para o relatório dos dados, "
    "/debug para ver as ferramentas usadas.\n"
)
PROMPT = "\nVocê: "


def audit_report(store: StoreData) -> str:
    """Counts and data-quality warnings found at startup (Spec 5)."""
    available = int(
        ((store.products["status"] == "active") & (store.products["stock_quantity"] > 0)).sum()
    )
    lines = [
        "Data audit",
        (
            f"- {len(store.categories)} categories, {len(store.products)} products ({available} available to buy), "
            f"{len(store.customers)} customers, {len(store.orders)} orders, {len(store.order_items)} order items, "
            f"{len(store.promotions)} promotions ({int(store.promotions['is_active'].sum())} active)"
        ),
        f"- Policy manual: {store.policy_text.count('--- Página')} pages, {len(store.policy_text):,} characters",
        "- Hard validations: all passed",
        "- Data-quality warnings:",
    ]
    lines.extend(f"  {line}" for line in store.audit.summary_lines())
    return "\n".join(lines)


def _format_debug(turn: Any) -> str:
    lines = [f"[debug] rounds={turn.rounds} stop={turn.stop_reason}"]
    for call in turn.tool_calls:
        flag = " ERROR" if call.is_error else ""
        lines.append(f"[debug] tool {call.name}({call.arguments}){flag}")
    usage = turn.usage
    lines.append(
        f"[debug] tokens: input={usage.input_tokens} output={usage.output_tokens} "
        f"cache_read={usage.cache_read_input_tokens} cache_write={usage.cache_creation_input_tokens}"
    )
    if turn.hit_round_cap:
        lines.append("[debug] tool-round cap reached")
    return "\n".join(lines)


def chat(
    agent: Any,
    store: StoreData,
    read: Callable[[str], str] = input,
    write: Callable[[str], None] = print,
) -> None:
    """Interactive loop. `read` and `write` are injectable for tests."""
    write(GREETING)
    debug = False
    while True:
        try:
            message = read(PROMPT).strip()
        except (EOFError, KeyboardInterrupt):
            write("\nAté logo!")
            return
        if not message:
            continue
        command = message.lower()
        if command in {"/sair", "/exit", "/quit"}:
            write("Até logo!")
            return
        if command == "/limpar":
            agent.reset()
            write("Conversa reiniciada.")
            continue
        if command == "/audit":
            write(audit_report(store))
            continue
        if command == "/debug":
            debug = not debug
            write(f"Modo debug {'ligado' if debug else 'desligado'}.")
            continue
        try:
            turn = agent.send(message)
        except Exception as exc:  # noqa: BLE001 - keep the chat alive on API or network errors
            write(f"Assistente: desculpe, tive um problema técnico ({type(exc).__name__}). Pode tentar de novo?")
            continue
        write(f"\nAssistente: {turn.text}")
        if debug:
            write(_format_debug(turn))


def _build_agent(store: StoreData, settings: Settings) -> Any:
    from emporio.agent import CustomerAgent

    return CustomerAgent(store, settings)


def main(
    argv: list[str] | None = None,
    read: Callable[[str], str] = input,
    write: Callable[[str], None] = print,
    agent_factory: Callable[[StoreData, Settings], Any] = _build_agent,
    settings: Settings | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m emporio", description="Empório da Música customer agent")
    parser.add_argument("--audit", action="store_true", help="validate the data and print the audit; no API key needed")
    args = parser.parse_args(argv)

    try:
        settings = settings or load_settings()
        store = load_store(settings.data_dir)
    except DataValidationError as exc:
        write(f"Could not load the store data from {settings.data_dir if settings else 'data/'}:\n{exc}")
        write("See data/README.md for the files to copy into data/.")
        return 1
    except ValueError as exc:
        write(f"Configuration error: {exc}")
        return 1

    if args.audit:
        write(audit_report(store))
        return 0
    if not settings.anthropic_api_key:
        write("ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key (see README).")
        return 1

    chat(agent_factory(store, settings), store, read, write)
    return 0
