"""Pilot moves to the brain's model when its own stays silent."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from types import SimpleNamespace as NS

import httpx
import pytest

from ultron.server import pilot_mode as pm
from ultron.server import ultron_brain as b


def text(s: str) -> str:
    return "data: " + json.dumps({"choices": [{"delta": {"content": s}}]})


KEEPALIVE = 'data: {"model": "keepalive"}'


@pytest.fixture
def ai(monkeypatch):
    """OmniRoute with scripted lines per model; `ai.asked` lists who was asked."""
    fake = NS(asked=[], lines={})

    @contextmanager
    def stream(_method, _url, json, **_kw):  # noqa: A002
        fake.asked.append(json["model"])

        def lines():
            for item in fake.lines[json["model"]]:
                if isinstance(item, Exception):
                    raise item
                if isinstance(item, float):
                    time.sleep(item)
                else:
                    yield item

        yield NS(raise_for_status=lambda: None, iter_lines=lines)

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr(b, "_endpoint", lambda m: ("http://127.0.0.1", {}, "brain"))
    monkeypatch.setattr(pm, "MODEL", "own")
    monkeypatch.setattr(pm, "FIRST_S", 0.1)
    monkeypatch.setitem(pm._SLOW, "until", 0.0)
    fake.lines["brain"] = [text("done")]
    return fake


@pytest.mark.parametrize(
    "silent",
    [
        [0.15, KEEPALIVE, 0.05, KEEPALIVE],
        [httpx.ReadTimeout("nothing at all")],
    ],
)
def test_a_silent_model_is_left_and_not_asked_again(ai, silent):
    ai.lines["own"] = silent
    assert list(pm._stream([])) == ["done"]
    assert list(pm._stream([])) == ["done"]
    assert ai.asked == ["own", "brain", "brain"]


def test_a_model_that_has_begun_may_take_its_time(ai):
    ai.lines["own"] = [text("click "), 0.15, KEEPALIVE, text("#1")]
    assert "".join(pm._stream([])) == "click #1"
    assert ai.asked == ["own"]


def test_no_second_model_once_text_was_written(ai):
    ai.lines["own"] = [text("click "), httpx.ReadTimeout("cut off")]
    got = pm._stream([])
    assert next(got) == "click "
    with pytest.raises(httpx.ReadTimeout):
        next(got)
    assert ai.asked == ["own"]


def test_the_last_model_is_waited_for(ai):
    ai.lines["own"] = [httpx.ReadTimeout("x")]
    ai.lines["brain"] = [0.15, KEEPALIVE, text("done")]
    assert list(pm._stream([])) == ["done"]
