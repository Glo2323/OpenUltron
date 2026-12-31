"""Stands in for the Claude Code CLI in tests. It speaks the event format that
Claude Code 2.1 printed when it was tried by hand, and really edits files.
What it does is chosen by a file named ``plan.json`` next to it."""

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
PLAN = json.loads((HERE / "plan.json").read_text())
ARGS = sys.argv[1:]


def out(**event):
    print(json.dumps(event), flush=True)


def option(name):
    return ARGS[ARGS.index(name) + 1] if name in ARGS else ""


def main():
    if ARGS == ["--version"]:
        print("2.1.358 (Claude Code)")
        return 0
    if ARGS[:2] == ["auth", "status"]:
        out(loggedIn=PLAN.get("signed_in", True), authMethod="claude.ai")
        return 0 if PLAN.get("signed_in", True) else 1
    if ARGS[:2] == ["agents", "--json"]:
        print(json.dumps(PLAN.get("sessions", [])))
        return 0
    prompt = sys.stdin.read()
    calls = HERE / "calls.jsonl"
    with calls.open("a") as f:
        f.write(json.dumps({"args": ARGS, "prompt": prompt, "cwd": os.getcwd(),
                            "env": sorted(os.environ)}) + "\n")  # fmt: skip
    number = len(calls.read_text().splitlines())
    session = option("--session-id") or option("--resume")
    out(type="system", subtype="init", session_id=session, model="fake")
    turn = PLAN["turns"][min(number, len(PLAN["turns"])) - 1]
    time.sleep(turn.get("sleep", 0))
    if turn.get("crash"):
        return 7
    if turn.get("auth_failed"):
        out(type="assistant", error="authentication_failed", session_id=session,
            message={"content": []})  # fmt: skip
        out(type="result", subtype="success", is_error=True, session_id=session,
            result="Not logged in", total_cost_usd=0)  # fmt: skip
        return 1
    for name, text in turn.get("files", {}).items():
        assert option("--permission-mode") == "acceptEdits"
        Path(name).parent.mkdir(parents=True, exist_ok=True)
        Path(name).write_text(text)
    out(type="assistant", session_id=session,
        message={"content": [{"type": "text", "text": turn["say"]}]})  # fmt: skip
    out(
        type="result",
        subtype="success",
        is_error=turn.get("is_error", False),
        session_id=session,
        result=turn["say"],
        total_cost_usd=0.01,
        num_turns=1,
        usage={"input_tokens": 10, "output_tokens": 5},
        permission_denials=[],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
