"""Tool lists stay usable by strict AI providers, on every platform."""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import ultron.server
from ultron.server import self_dev, ultron_brain

SERVER = Path(ultron.server.__file__).parent


def test_no_tool_is_defined_twice():
    names = Counter(t["function"]["name"] for t in ultron_brain._all_tools())
    assert [n for n, count in names.items() if count > 1] == []


def test_no_desktop_tool_is_defined_twice():
    # desktop_control only imports on Windows, so its list is read, not run
    tree = ast.parse((SERVER / "desktop_control.py").read_text(encoding="utf-8"))
    tools = next(
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign) and node.targets[0].id == "TOOLS"
    )
    names = Counter(t["function"]["name"] for t in ast.literal_eval(tools))
    assert names["desktop_scroll"] == 1
    assert max(names.values()) == 1


def test_self_dev_has_its_rules():
    assert "Never" in self_dev._rules()


def test_checking_on_claude_is_not_the_self_test_list():
    for said in ("check what Claude is working on", "which project checks failed"):
        for pattern, action in ultron_brain._INSTANT:
            match = pattern.fullmatch(said)
            out = action(match) if match else None
            assert out != ("self_dev", {"action": "list"}), said
