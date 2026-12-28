"""Forgetting deletes only the facts that have the user's words in them."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from ultron.server import assistant_tools, ultron_safety  # noqa: E402


@pytest.fixture(autouse=True)
def _own_db(tmp_path, monkeypatch):
    monkeypatch.setattr(ultron_safety, "DB_PATH", tmp_path / "ultron.db")


def _forget(words: str, *facts: str) -> tuple[str, list[str]]:
    """Remember *facts*, forget *words*: the answer, and the facts that are left."""
    for fact in facts:
        assistant_tools.run("remember", {"fact": fact}, "remember this")
    answer = assistant_tools.run("forget", {"fact": words}, "forget this")
    return answer, sorted(assistant_tools.memory_facts())


def test_forget_leaves_facts_with_the_word_inside_another_word():
    others = [
        "I moved to Gwalior for education",
        "My medication is taken at 9 pm",
        "Vacation starts 3 March",
    ]
    answer, left = _forget("cat", "My cat is called Milo", *others)
    assert left == others
    assert answer == "Forgot: My cat is called Milo"


@pytest.mark.parametrize(
    ("words", "fact"),
    [
        ("CAT", "my cat is called Milo"),
        ("cat", "The cat's food is in the kitchen"),
        ("called milo", "My cat is called Milo."),
        ("My cat is called Milo", "My cat is called Milo"),
        ("cat", "Vacation is when the cat stays with Mum"),
        ("\u00c9COLE", "Mon \u00e9cole est loin"),
        (
            "\u0915\u0941\u0924\u094d\u0924\u093e",
            "\u092f\u0939 \u0915\u0941\u0924\u094d\u0924\u093e \u0939\u0948",
        ),
        ("\u732b", "\u6211\u7684\u732b\u53eb\u7c73\u6d1b"),
        ("100%", "Battery limit is 100%"),
    ],
)
def test_forget_finds_whole_words(words, fact):
    assert _forget(words, fact, "I like tea") == (f"Forgot: {fact}", ["I like tea"])


@pytest.mark.parametrize("words", ["%", "_", ".", "a%", "t_a"])
def test_forget_takes_wildcards_and_punctuation_as_they_are(words):
    facts = ["I live in Pune.", "I like tea."]
    _, left = _forget(words, *facts)
    assert left == sorted(facts)


def test_forget_does_not_split_a_hindi_word():
    # The vowel sign after the last letter makes it another word (kal, kala).
    fact = "\u0915\u0932\u093e \u092a\u0938\u0902\u0926 \u0939\u0948"
    answer, left = _forget("\u0915\u0932", fact)
    assert left == [fact]
    assert answer == "I had nothing like that saved."
