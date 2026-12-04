"""Run the behavioral evaluation against the live model.

    python eval/run_eval.py                 # all cases
    python eval/run_eval.py --case coming_soon --case off_topic
    python eval/run_eval.py --transcripts   # also write one Markdown transcript per case

Results go to outputs/eval/ (git-ignored). Exit code is 1 when any case fails.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import replace
from datetime import datetime

try:  # python eval/run_eval.py
    from cases import CASES, EvalCase
except ModuleNotFoundError:  # python -m eval.run_eval
    from eval.cases import CASES, EvalCase

from emporio.agent import CustomerAgent
from emporio.config import load_settings
from emporio.data import load_store


def run_case(case: EvalCase, store, base_settings) -> dict:
    settings = replace(base_settings, store_now=datetime.fromisoformat(case.store_now), store_today=None)
    agent = CustomerAgent(store, settings)
    started = time.time()
    turns = [agent.send(message) for message in case.turns]
    elapsed = time.time() - started
    checks = []
    for check in case.checks:
        try:
            ok, detail = check(turns)
        except Exception as exc:  # noqa: BLE001 - a broken check fails the case, it doesn't stop the run
            ok, detail = False, f"check error: {exc!r}"
        checks.append({"ok": ok, "detail": detail})
    usage = {
        key: sum(getattr(turn.usage, key) for turn in turns)
        for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    }
    return {
        "case_id": case.case_id,
        "description": case.description,
        "passed": all(c["ok"] for c in checks),
        "checks": checks,
        "seconds": round(elapsed, 1),
        "usage": usage,
        "turns": [
            {
                "user": turn.user_message,
                "assistant": turn.text,
                "stop_reason": turn.stop_reason,
                "tool_calls": [{"name": c.name, "arguments": c.arguments, "is_error": c.is_error} for c in turn.tool_calls],
            }
            for turn in turns
        ],
    }


def transcript_markdown(result: dict, store_now: str) -> str:
    lines = [f"# {result['description']}", "", f"Case `{result['case_id']}`, store clock {store_now}.", ""]
    for turn in result["turns"]:
        lines += [f"**Cliente:** {turn['user']}", ""]
        for call in turn["tool_calls"]:
            lines.append(f"> tool `{call['name']}` {json.dumps(call['arguments'], ensure_ascii=False)}")
        if turn["tool_calls"]:
            lines.append("")
        lines += [f"**Assistente:** {turn['assistant']}", ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", action="append", help="run only these case ids")
    parser.add_argument("--transcripts", action="store_true", help="write a Markdown transcript per case")
    args = parser.parse_args()

    settings = load_settings()
    if not settings.anthropic_api_key:
        print("ANTHROPIC_API_KEY is not set (see .env.example).")
        return 1
    store = load_store(settings.data_dir)
    selected = [c for c in CASES if not args.case or c.case_id in args.case]
    out_dir = settings.outputs_dir / "eval"
    out_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for case in selected:
        result = run_case(case, store, settings)
        results.append(result)
        mark = "PASS" if result["passed"] else "FAIL"
        print(f"{mark}  {case.case_id:<38} {result['seconds']:>5.1f}s")
        for check in result["checks"]:
            if not check["ok"]:
                print(f"        - {check['detail']}")
        if args.transcripts:
            (out_dir / f"{case.case_id}.md").write_text(transcript_markdown(result, case.store_now), encoding="utf-8")

    passed = sum(r["passed"] for r in results)
    totals = {k: sum(r["usage"][k] for r in results) for k in results[0]["usage"]} if results else {}
    print(f"\n{passed}/{len(results)} cases passed  model={settings.anthropic_model} effort={settings.anthropic_effort}")
    print(f"tokens: {totals}")
    summary = {"model": settings.anthropic_model, "effort": settings.anthropic_effort, "passed": passed,
               "total": len(results), "usage": totals, "results": results}
    (out_dir / "results.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
