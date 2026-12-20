"""Game mode: profiles, play method injection, web learning, screen look."""

from __future__ import annotations

import pytest

from ultron.server import game_mode
from ultron.server.ultron_safety import db


@pytest.fixture(autouse=True)
def clean_games():
    with db() as con:
        con.execute("DELETE FROM games")
    yield
    with db() as con:
        con.execute("DELETE FROM games")


def test_profile_save_lesson_dedupe_and_secret_rejection():
    p = game_mode.save_profile(
        "2048",
        platform="browser",
        url="https://play2048.co/",
        controls="Arrow keys slide tiles",
        strategy="Keep the largest tile in a corner",
        lesson="Don't chase small merges in the middle",
    )
    assert p["platform"] == "browser"
    assert p["lessons"] == ["Don't chase small merges in the middle"]
    game_mode.save_profile("2048", lesson="Don't chase small merges in the middle")
    assert len(game_mode.profile("2048")["lessons"]) == 1
    game_mode.save_profile("2048", result="score 512")
    assert game_mode.profile("2048")["last_result"] == "score 512"
    with pytest.raises(ValueError):
        game_mode.save_profile("2048", strategy="password: hunter2")
    assert len(game_mode.profiles()) == 1
    assert game_mode.forget_profile("2048") == 1
    assert game_mode.profile("2048") is None


def test_context_is_only_for_games_and_injects_saved_profile():
    assert game_mode.context("play despacito on youtube") == ""
    generic = game_mode.context("let's play chess")
    assert "How to play:" in generic
    assert "game_look" in generic

    game_mode.save_profile(
        "Chess", controls="Drag pieces or click", strategy="Control the centre"
    )
    saved = game_mode.context("let's play chess again")
    assert "Game profile for Chess" in saved
    assert "Control the centre" in saved


def test_game_notes_tool_reads_updates_and_lists():
    assert "No saved games" in game_mode.run("game_notes", {}, "")
    out = game_mode.run(
        "game_notes",
        {"game": "Tetris", "controls": "Arrow keys move, Up rotates"},
        "",
    )
    assert "controls: Arrow keys move" in out
    listed = game_mode.run("game_notes", {}, "")
    assert "Tetris" in listed
    assert "Saved games" in game_mode.run("game_notes", {}, "")


def test_learn_researches_and_saves_profile(monkeypatch):
    monkeypatch.setattr(
        game_mode,
        "web_search",
        lambda q: [
            {
                "title": "How to play 2048",
                "snippet": "Use arrow keys to merge tiles and reach 2048.",
            }
        ],
    )
    monkeypatch.setattr(
        game_mode,
        "_chat",
        lambda messages: {
            "content": '{"controls": "Arrow keys slide tiles", '
            '"strategy": "Merge equal tiles into a corner", '
            '"lessons": ["Keep the biggest tile in a corner"]}'
        },
    )
    out = game_mode.run("game_learn", {"game": "2048", "platform": "browser"}, "")
    assert "Saved notes for 2048" in out
    p = game_mode.profile("2048")
    assert p["controls"] == "Arrow keys slide tiles"
    assert p["strategy"] == "Merge equal tiles into a corner"
    assert p["lessons"] == ["Keep the biggest tile in a corner"]


def test_game_look_uses_cloud_vision(monkeypatch):
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(
        game_mode, "_grab_screen", lambda app="": ("BASE64", "2048 - Chrome")
    )
    monkeypatch.setattr(
        game_mode,
        "_vision_cloud",
        lambda b64, q: seen.append((b64, q)) or "Board: 2 4 / 8 16. Score 32.",
    )
    out = game_mode.run(
        "game_look", {"question": "Read the board and score", "app": "Chrome"}, ""
    )
    assert "Score 32" in out
    assert seen == [("BASE64", "Read the board and score")]


def test_game_tools_are_wired_into_the_brain():
    from ultron.server import ultron_brain

    names = {t["function"]["name"] for t in ultron_brain._tools()}
    assert {"game_learn", "game_look", "game_notes"} <= names
    guard = ultron_brain._guard_prompt()
    assert "game_look" in guard
    assert "game_notes" in guard
