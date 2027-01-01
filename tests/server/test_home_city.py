"""The user's city: what they say counts, every morning, over what a model believes."""

import json

import pytest

from tests.projects.conftest import home  # noqa: F401
from ultron.server import assistant_tools, home_city, ultron_brain
from ultron.server.ultron_safety import _lock, db

PLACES = {
    "dallas": "Dallas, Texas, United States",
    "garland, texas": "Garland, Texas, United States",
    "houston": "Houston, Texas, United States",
}


@pytest.fixture(autouse=True)
def data(home, monkeypatch):  # noqa: F811
    monkeypatch.setattr("ultron.server.ultron_safety.DB_PATH", home / "ultron.db")
    monkeypatch.delenv("ULTRON_HOME_CITY", raising=False)
    monkeypatch.setattr(
        ultron_brain,
        "_geocode",
        lambda q: {"label": PLACES[q.lower()]} if q.lower() in PLACES else None,
    )


def brief(monkeypatch, **args):
    asked = []
    monkeypatch.setattr(ultron_brain, "get_weather", lambda c: asked.append(c) or {})
    monkeypatch.setattr(ultron_brain, "check_email", lambda n: [])
    monkeypatch.setattr(assistant_tools, "calendar_events", lambda *a, **k: [])
    monkeypatch.setattr("ultron.server.news.for_brief", lambda: [])
    assistant_tools.run("morning_brief", args, "good morning")
    return asked


@pytest.mark.parametrize(
    "said",
    [
        "I live in Dallas",
        "No, I live in Dallas, not Houston.",
        "I'm in Dallas, not Houston",
        "No. I'm not in Houston, I'm in Dallas",
        "my location is Dallas",
        "You got my location wrong, I live in Dallas",
        "change my city to Dallas",
        "Ultron, remember that I live in Dallas",
        "morning brief was nice but my location is wrong I'm in Dallas",
        "You have the wrong city again. I’m in Dallas.",
    ],
)
def test_a_correction_counts_from_then_on(monkeypatch, said):
    monkeypatch.setenv("ULTRON_HOME_CITY", "Houston")
    with _lock, db() as con:
        con.execute("INSERT INTO memory (fact, ts) VALUES ('I live in Houston', 1)")
    told = ultron_brain._instant("t", said)
    assert "you live in Dallas, Texas" in told
    # The model's own idea of the city has no say.
    assert brief(monkeypatch, city="Houston") == ["Dallas, Texas, United States"]
    assert assistant_tools.memory_facts() == ["I live in Dallas, Texas, United States"]


@pytest.mark.parametrize(
    "said",
    [
        "my city is great",
        "I live in a small house",
        "I'm in trouble",
        "I live in Nowhereville",
        "I'm in Dallas this week",
        "what's the weather in Dallas",
        "my location is wrong, I'm in a meeting",
        "the weather was wrong yesterday. My parents said it is in Dallas",
        "my location is wrong, I'm in Dallas so give me the brief again",
    ],
)
def test_other_sentences_change_nothing(said):
    place = home_city.heard(said)
    assert not (place and home_city.save(place, sure=False))
    assert home_city.get() == ""


def test_what_was_remembered_before_counts(monkeypatch):
    monkeypatch.setenv("ULTRON_HOME_CITY", "Houston")
    with _lock, db() as con:
        con.execute("INSERT INTO memory (fact, ts) VALUES ('I live in Dallas', 1)")
    assert brief(monkeypatch) == ["Dallas"]


def test_a_model_saves_only_what_the_user_named():
    run = assistant_tools.run
    asked = {"city": "Houston"}
    assert "just named" in run("set_home_city", asked, "my location is wrong")
    assert home_city.get() == ""
    told = run("set_home_city", {"city": "Garland, Texas"}, "it's garland texas buddy")
    assert "Garland, Texas" in told and home_city.get() == PLACES["garland, texas"]


def test_no_tool_text_has_a_city_to_copy():
    """With none saved, a model told the weather of the example city."""
    weather = [t for t in ultron_brain.TOOLS if "weather" in t["function"]["name"]]
    texts = json.dumps([weather, assistant_tools.TOOLS])
    assert not any(c in texts for c in ("Hyderabad", "Kerala", "Pune"))


def test_forgetting_it(monkeypatch):
    ultron_brain._instant("t", "I live in Dallas")
    assistant_tools.run("forget", {"fact": "Dallas"}, "forget that I live in Dallas")
    assert home_city.get() == ""
    assert "city" in json.dumps(ultron_brain.get_weather("")).lower()


def test_without_a_network_the_words_count(monkeypatch):
    def down(q):
        raise OSError("offline")

    monkeypatch.setattr(ultron_brain, "_geocode", down)
    assert "Dallas" in ultron_brain._instant("t", "I live in Dallas")
    assert home_city.get() == "Dallas"
