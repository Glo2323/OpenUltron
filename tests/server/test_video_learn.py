"""Video learning: YouTube transcript, summary, saved notes, prompt injection."""

from __future__ import annotations

import pytest

from ultron.server import video_learn
from ultron.server.ultron_safety import db


@pytest.fixture(autouse=True)
def clean_videos():
    with db() as con:
        con.execute("DELETE FROM videos")
    yield
    with db() as con:
        con.execute("DELETE FROM videos")


def test_resolve_video_urls_and_ids():
    for raw, vid in (
        ("https://www.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw"),
        ("https://youtu.be/jNQXAC9IVRw?t=3", "jNQXAC9IVRw"),
        ("https://www.youtube.com/shorts/jNQXAC9IVRw", "jNQXAC9IVRw"),
        ("jNQXAC9IVRw", "jNQXAC9IVRw"),
    ):
        assert video_learn._resolve_video(raw) == (
            vid,
            f"https://www.youtube.com/watch?v={vid}",
        )


def test_save_video_notes_context_and_query():
    p = video_learn.save_video(
        "vid1",
        "https://www.youtube.com/watch?v=vid1",
        "Photosynthesis basics",
        "Science Lab",
        "Plants turn light into chemical energy.",
        ["Chlorophyll captures light", "Water and CO2 become sugar"],
        ["Plants need light and water"],
        ["photosynthesis", "plants", "biology"],
        "full transcript",
    )
    assert p["title"] == "Photosynthesis basics"
    assert p["key_points"][0] == "Chlorophyll captures light"
    assert video_learn.context("how are you") == ""
    ctx = video_learn.context("what did you learn from the video?")
    assert "Photosynthesis basics" in ctx
    ctx2 = video_learn.context("explain photosynthesis in plants")
    assert "Chlorophyll" in ctx2
    listed = video_learn.run("video_notes", {"query": "photosynthesis"}, "")
    assert "Plants turn light" in listed
    assert "haven't saved" in video_learn.run("video_notes", {"query": "zzzz"}, "")
    assert video_learn.forget_video("vid1") == 1


def test_watch_video_plays_learns_and_saves(monkeypatch):
    played: list[str] = []
    monkeypatch.setattr(
        video_learn,
        "_resolve_video",
        lambda raw: ("abc12345678", "https://www.youtube.com/watch?v=abc12345678"),
    )
    monkeypatch.setattr(
        video_learn,
        "_play_video",
        lambda url: played.append(url) or "Opened the video in Chrome.",
    )
    monkeypatch.setattr(
        video_learn,
        "_fetch_metadata",
        lambda vid, url: {
            "title": "How to bake bread",
            "channel": "Baker",
            "description": "",
        },
    )
    monkeypatch.setattr(
        video_learn,
        "_fetch_transcript",
        lambda vid: "Mix flour and water. Knead for ten minutes. Bake hot.",
    )
    monkeypatch.setattr(
        video_learn,
        "_summarize",
        lambda title, channel, content, focus: {
            "summary": "Mix flour and water, knead, then bake hot.",
            "key_points": ["Knead for ten minutes", "Bake at high heat"],
            "lessons": ["Kneading builds gluten"],
            "topics": ["bread", "baking"],
        },
    )
    out = video_learn.run(
        "watch_video",
        {"url_or_query": "https://youtu.be/abc12345678"},
        "go on youtube and play this video",
    )
    assert played == ["https://www.youtube.com/watch?v=abc12345678"]
    assert "How to bake bread" in out
    assert "Knead for ten minutes" in out
    saved = video_learn.video("abc12345678")
    assert saved is not None
    assert saved["lessons"] == ["Kneading builds gluten"]
    ctx = video_learn.context("tell me about bread baking video")
    assert "How to bake bread" in ctx


def test_watch_without_captions_uses_description(monkeypatch):
    monkeypatch.setattr(
        video_learn, "_resolve_video", lambda raw: ("vid2", "https://youtu.be/vid2")
    )
    monkeypatch.setattr(
        video_learn,
        "_fetch_metadata",
        lambda v, u: {
            "title": "Short clip",
            "channel": "Test",
            "description": "A short description about testing.",
        },
    )

    def no_caps(vid):
        raise RuntimeError("No captions available")

    monkeypatch.setattr(video_learn, "_fetch_transcript", no_caps)
    monkeypatch.setattr(
        video_learn,
        "_summarize",
        lambda title, channel, content, focus: {
            "summary": "Learned from description.",
            "key_points": [],
            "lessons": [],
            "topics": ["testing"],
        },
    )
    out = video_learn.watch("vid2", play=False)
    assert "description only" in out
    assert video_learn.video("vid2")["title"] == "Short clip"


def test_save_video_rejects_secrets():
    with pytest.raises(ValueError):
        video_learn.save_video(
            "vid3",
            "https://youtube.com/watch?v=vid3",
            "t",
            "c",
            "password: hunter2",
            [],
            [],
            [],
            "",
        )


def test_video_tools_are_wired_into_the_brain():
    from ultron.server import ultron_brain

    names = {t["function"]["name"] for t in ultron_brain._tools()}
    assert {"watch_video", "video_notes"} <= names
    guard = ultron_brain._guard_prompt()
    assert "watch_video" in guard
    assert "video_notes" in guard
