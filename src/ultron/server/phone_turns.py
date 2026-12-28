"""Phone prompts that finish even when the phone goes away.

An iPhone suspends the web app when it is locked or another app is opened, and
the open reply stream breaks. Without this, the server would stop working on the
prompt right there. A phone prompt that carries a ``turn_id`` instead runs in its
own thread: the stream only listens to it. The phone can ask afterwards how it
ended (``GET /v1/ultron/reply/status``) and can stop it on purpose
(``POST /v1/ultron/reply/cancel``); losing the connection is not a stop.

States say only what was observed here: ``running``, ``done`` (the reply was
produced to its end), ``failed``, ``stopped`` (the phone asked), or ``unknown``.
"""

from __future__ import annotations

import contextvars
import logging
import queue
import re
import threading
import time
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

_KEEP = 20  # turns
_KEEP_SECONDS = 3600.0
_ID = re.compile(r"[A-Za-z0-9-]{8,40}")
_END = object()

_LOCK = threading.Lock()
_TURNS: dict[str, "Turn"] = {}


@dataclass
class Turn:
    """One phone prompt and how it is going."""

    id: str
    state: str = "running"
    text: str = ""
    at: float = field(default_factory=time.time)
    stop: threading.Event = field(default_factory=threading.Event)


def valid_id(turn_id: str | None) -> bool:
    return bool(turn_id and _ID.fullmatch(turn_id))


def _add(turn: Turn) -> bool:
    now = time.time()
    with _LOCK:
        if turn.id in _TURNS:
            return False
        old = [t for t in _TURNS.values() if t.state != "running"]
        old.sort(key=lambda t: t.at)
        for i, t in enumerate(old):
            if now - t.at > _KEEP_SECONDS or len(old) - i >= _KEEP:
                del _TURNS[t.id]
        _TURNS[turn.id] = turn
        return True


def status(turn_id: str) -> dict[str, Any]:
    with _LOCK:
        turn = _TURNS.get(turn_id)
        if turn is None:
            return {"state": "unknown", "text": ""}
        return {"state": turn.state, "text": turn.text}


def cancel(turn_id: str) -> bool:
    """Stop before the next step. True when it was still running."""
    with _LOCK:
        turn = _TURNS.get(turn_id)
        if turn is None or turn.state != "running":
            return False
        turn.stop.set()
        return True


def run(
    turn_id: str,
    chunks: Generator[str, None, None],
    *,
    is_text: Callable[[str], bool],
    failed: Callable[[], bool],
    on_end: Callable[[str, str], None],
) -> Iterator[str]:
    """Stream *chunks* while a thread drives them to the end.

    *is_text* tells the answer from status frames. *failed* says whether the
    producer caught an error. *on_end* gets the final state and the answer, whether
    or not the phone is still there, and before the stream closes.
    """
    turn = Turn(turn_id)
    if not _add(turn):
        # The same prompt sent twice (a retried request) must not run twice.
        chunks.close()
        return
    out: queue.Queue[Any] = queue.Queue()

    def drive() -> None:
        state = "failed"
        try:
            for chunk in chunks:
                if turn.stop.is_set():
                    break
                if is_text(chunk):
                    with _LOCK:
                        turn.text += chunk
                out.put(chunk)
                if turn.stop.is_set():
                    break
            state = (
                "stopped" if turn.stop.is_set() else "failed" if failed() else "done"
            )
        except Exception:
            logger.warning("Phone prompt failed", exc_info=True)
        finally:
            chunks.close()
            with _LOCK:
                turn.state = state
                turn.at = time.time()
            try:
                on_end(state, turn.text)
            except Exception:
                logger.warning("After a phone prompt", exc_info=True)
            out.put(_END)

    context = contextvars.copy_context()  # time zone and owner of this request
    threading.Thread(
        target=context.run, args=(drive,), daemon=True, name="ultron-phone-turn"
    ).start()

    while (chunk := out.get()) is not _END:
        yield chunk
