"""What the user and Claude Code said to each other on this PC.

Claude Code keeps each conversation in a file of its own. Only the words of both
sides are read, only for folders the user approved, and never what tools printed.

The user chose that their words stay on this PC. So the Projects page shows them, and
they never go into the chat: from there they would reach the AI model with the next
question, and an online voice when they are spoken. Chats on claude.ai aren't on this
PC, so they can't be read here.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from ultron.projects import policy

# Read from the end, in pieces. One pasted picture is a line of megabytes, so the last
# words can be far from the end of the file.
CHUNK_BYTES = 1_000_000
MOST_BYTES = 150_000_000
_NOT_WORDS = re.compile(
    r"<(system-reminder|command-\w+|local-command-\w+|task-notification|ide_\w+)\b"
    r".*?</\1>",
    re.S,
)
# Text other programs put in the user's place. It isn't what the user said.
_NOT_THE_USER = re.compile(
    r"\s*(?:<[a-z][\w-]*[\s>]|\[(?:SYSTEM|MESSAGE FROM|Request interrupted)|Caveat: )"
)


def folder_of(project: Path) -> Path:
    """Where Claude Code keeps the conversations of a folder."""
    name = re.sub(r"[^A-Za-z0-9]", "-", str(project))
    return Path.home() / ".claude" / "projects" / name


def _files(project: Path) -> list[Path]:
    found = []
    try:
        for path in folder_of(project).glob("*.jsonl"):
            found.append((path.stat().st_mtime, path))
    except OSError:
        pass
    return [path for _, path in sorted(found, reverse=True)]


def _lines_from_end(path: Path) -> Iterator[bytes]:
    """The whole lines of a file, the last one first."""
    with path.open("rb") as f:
        at = f.seek(0, 2)
        stop = max(0, at - MOST_BYTES)
        pieces: list[bytes] = []  # of the line whose start isn't read yet, last first
        while at > stop:
            size = min(CHUNK_BYTES, at - stop)
            at -= size
            f.seek(at)
            first, *rest = f.read(size).split(b"\n")
            if rest:
                yield b"".join([rest.pop(), *reversed(pieces)])
                yield from reversed(rest)
                pieces = []
            pieces.append(first)
        if at == 0:
            yield b"".join(reversed(pieces))


def _words(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        str(part.get("text") or "")
        for part in content
        if isinstance(part, dict) and part.get("type") == "text"
    )


_CHAT = re.compile(r"<message\b(?P<about>[^>]*)>(?P<text>.*?)</message>", re.S)


def _own_words(text: str) -> str:
    """What the user wrote, out of what was put around it, or ""."""
    bare = re.sub(r'^(?:@"[^"\n]*"\s*)+', "", text)  # files sent along
    sent = "(sent a file)" if bare != text else ""
    text = bare
    if text.startswith("<wake"):  # a chat elsewhere, passed on to Claude Code here
        text = "\n".join(
            html.unescape(m["text"])
            for m in _CHAT.finditer(text)
            if 'from="human"' in m["about"] and 'trust="principal"' in m["about"]
        ).strip()
        return text or sent
    text = re.sub(r"</?pasted_content\b[^>]*>", "", text).strip()
    return "" if _NOT_THE_USER.match(text) else text or sent


def _time(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _records(path: Path) -> Iterator[dict[str, Any]]:
    """What both sides put into one conversation, the last first."""
    for line in _lines_from_end(path):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("type") not in ("user", "assistant"):
            continue
        if (
            item.get("isSidechain")
            or item.get("isMeta")
            or item.get("isCompactSummary")
        ):
            continue
        yield item


def read(path: Path, limit: int = 20) -> list[dict[str, Any]]:
    """The last things said in one conversation, oldest first, without secrets."""
    from ultron.server.ultron_safety import redact

    said: list[dict[str, Any]] = []  # newest first
    for item in _records(path):
        message = item.get("message")
        text = _words(message.get("content") if isinstance(message, dict) else None)
        text = _NOT_WORDS.sub("", text).strip()
        who = "you" if item["type"] == "user" else "claude"
        text = _own_words(text) if who == "you" else text
        if not text:
            continue
        if said and said[-1]["who"] == who == "claude":
            said[-1]["text"] = f"{text}\n{said[-1]['text']}"  # one answer, in pieces
        elif len(said) == limit:
            break
        else:
            said.append({"who": who, "text": text, "ts": _time(item.get("timestamp"))})
    return [{**s, "text": redact(s["text"])[-1500:]} for s in reversed(said)]


def recent(project: Path, limit: int = 20) -> dict[str, Any]:
    """The newest conversation in a project that has words in it."""
    if not policy.is_approved(project):
        raise policy.Refused(f"{project} isn't in a folder you approved.")
    files = _files(project)
    for path in files[:5]:
        try:
            said = read(path, limit)
        except OSError:
            continue
        if said:
            return {"id": path.stem, "said": said, "count": len(files)}
    return {"id": "", "said": [], "count": len(files)}


# -- what Ultron and an agent say to each other ------------------------------------

_MOST_SAID, _LONGEST = 200, 8000
_DOES = {
    "Read": "Reads", "Edit": "Changes", "MultiEdit": "Changes", "Write": "Writes",
    "Grep": "Searches for", "Glob": "Looks for", "Bash": "Runs", "Shell": "Runs",
}  # fmt: skip


def _step(part: dict[str, Any], workspace: str) -> str:
    """One thing the agent does, without the contents of files."""
    name, given = str(part.get("name") or ""), part.get("input")
    given = given if isinstance(given, dict) else {}
    about = next(
        (
            str(given[k])
            for k in ("file_path", "command", "pattern", "path")
            if given.get(k)
        ),
        "",
    )
    return step_words(name, about, workspace)


def step_words(name: str, about: str, workspace: str) -> str:
    """ "Changes app.py": the same words for every agent's tools."""
    name = name[:1].upper() + name[1:]
    if about.lower().startswith(workspace.lower()):
        about = about[len(workspace) :].lstrip("\\/") or "the project folder"
    # A command can write a whole file: its first line says enough.
    first = about.strip().split("\n")[0].strip()
    if first != about.strip() or len(first) > 200:
        about = f"{first[:200].rstrip()} …"
    return f"{_DOES.get(name, f'Uses {name}')} {about}".strip()


def _between(path: Path, workspace: str) -> list[dict[str, Any]]:
    """One conversation between Ultron and Claude, the last first."""
    from ultron.autonomy.claude_executor import RULES

    said: list[dict[str, Any]] = []
    for item in _records(path):
        message, ts = item.get("message"), _time(item.get("timestamp"))
        content = message.get("content") if isinstance(message, dict) else None
        if item["type"] == "user":
            text = _NOT_WORDS.sub("", _words(content)).strip()
            if text and not _NOT_THE_USER.match(text):
                text = text.removeprefix(RULES).strip()
                said.append({"who": "ultron", "text": text, "ts": ts})
            continue
        for part in reversed(content if isinstance(content, list) else [content]):
            if isinstance(part, dict) and part.get("type") == "tool_use":
                step = _step(part, workspace)
                said.append({"who": "step", "text": step, "ts": ts})
            elif text := _words([part] if isinstance(part, dict) else part).strip():
                said.append({"who": "agent", "text": text, "ts": ts})
        if len(said) > _MOST_SAID:
            break
    return said


def of_task(d: dict[str, Any], project: Path) -> dict[str, Any]:
    """What Ultron and the agent of a task said to each other so far, oldest first.

    ``whole`` is False when only the request and the last answer are known: the local
    model keeps no record, and Claude Code deletes old ones.
    """
    from ultron.projects import agents, chatlog, delegate
    from ultron.server.ultron_safety import redact

    if not policy.is_approved(project):
        raise policy.Refused(f"{project} isn't in a folder you approved.")
    said: list[dict[str, Any]] = []
    if d["agent"] == "claude":
        kept = Path.home() / ".claude" / "projects"
        for session in delegate.sessions_of(d):
            if not re.fullmatch(r"[\w-]+", session):
                continue
            for path in kept.glob(f"*/{session}.jsonl"):
                try:
                    said += reversed(_between(path, d["workspace"]))
                except OSError:
                    pass  # it is being written
    elif task := delegate.task_of(d):
        said = chatlog.read(task.id)
    whole = bool(said)
    if not said:
        task = delegate.task_of(d)
        said = [{"who": "ultron", "text": d["request"], "ts": d["created"]}]
        answer = d["result"].get("said") or (task.result if task else "")
        if answer:
            said.append({"who": "agent", "text": answer, "ts": d["updated"]})
    left_out = max(0, len(said) - _MOST_SAID)
    shown = []
    for s in said[left_out:]:
        text = redact(s["text"])
        if len(text) > _LONGEST:
            text = text[:_LONGEST] + "\n[The rest is left out here.]"
        shown.append({**s, "text": text})
    return {
        "agent": agents.NAMES[d["agent"]], "said": shown, "whole": whole,
        "left_out": bool(left_out),
    }  # fmt: skip


__all__ = ["folder_of", "of_task", "read", "recent"]
