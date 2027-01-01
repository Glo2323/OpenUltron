"""Stands in for the OpenCode CLI in tests. It prints the events that OpenCode 1.19 and
2.7 printed when they were tried by hand, and really edits files."""

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
PLAN = json.loads((HERE / "plan.json").read_text())
ARGS = sys.argv[1:]


def out(kind, session, **part):
    print(json.dumps({"type": kind, "sessionID": session, "part": part}), flush=True)


def main():
    if ARGS == ["--version"]:
        print("opencode v2.7.0")
        return 0
    if ARGS == ["run", "--help"]:
        print("--standalone  Run with a private server")
        return 0
    if ARGS == ["models"]:
        print("opencode/small-free\nollama/qwen3.5:9b")
        return 0
    prompt = sys.stdin.buffer.read().decode("utf-8")
    rules = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])["permission"]
    calls = HERE / "calls.jsonl"
    with calls.open("a") as f:
        line = {"args": ARGS, "prompt": prompt, "cwd": os.getcwd(), "rules": rules}
        f.write(json.dumps(line) + "\n")
    number = len(calls.read_text().splitlines())
    session = ARGS[ARGS.index("--session") + 1] if "--session" in ARGS else "ses_1"
    turn = PLAN["turns"][min(number, len(PLAN["turns"])) - 1]
    if turn.get("error"):
        error = {"name": "APIError", "data": {"message": turn["error"]}}
        print(json.dumps({"type": "error", "sessionID": session, "error": error}))
        return 1
    for name, text in turn.get("files", {}).items():
        given = {"path": str(Path(name).resolve()), "newString": text}
        state = {"status": "completed", "input": given}
        if rules["edit"] == "deny":
            why = "a rule which prevents you from using this specific tool call"
            state = {"status": "error", "input": given, "error": why}
        else:
            Path(name).parent.mkdir(parents=True, exist_ok=True)
            Path(name).write_text(text)
        out("text", session, type="text", text="I look first.")
        out("tool_use", session, type="tool", tool="edit", state=state)
    time.sleep(turn.get("sleep", 0))
    out("text", session, type="text", text=turn["say"])
    used = {"input": 10, "output": 5, "cache": {"read": 0}}
    out("step_finish", session, cost=0, tokens=used)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
