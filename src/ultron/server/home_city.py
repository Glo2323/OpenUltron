"""Where the user lives: one saved answer, for the weather and the morning brief.

What the user says counts over ``ULTRON_HOME_CITY`` and over anything a model
believes. It is never guessed.
"""

from __future__ import annotations

import os
import re
import time

_PLACE = r"(?P<place>[^\W\d][\w .,'’\-]{1,59}?)"
_NOT = r"(?:,? (?:and )?not (?:in )?[\w .,'’\-]{2,60})?"
_IM = r"i(?:['’]?m| am)"
_BEFORE = (
    r"(?:(?:no|nope|hey|ultron|sir|wrong|actually|please|"
    r"that(?:['’]?s| is) (?:wrong|not right|incorrect|not (?:my|the right) "
    r"(?:city|location|place))|"
    r"(?:my|the|your) (?:city|location|weather) is wrong|"
    r"you(?:['’]?ve| have)? (?:got|get|have|keep getting) my (?:city|location) wrong)"
    r"[,.!;:\s]+)*"
)
_SAID = [
    re.compile(_BEFORE + what + r"(?: now| please)?\W*", re.I)
    for what in (
        r"(?:remember (?:that )?)?i (?:actually |now |really |just )?live in "
        + _PLACE + _NOT,
        r"(?:remember (?:that )?)?my (?:home |current |real |actual |right |correct )*"
        r"(?:city|town|location) is (?:actually )?(?P<in>in )?" + _PLACE + _NOT,
        r"(?:set|change|update|correct|fix) my (?:home )?(?:city|town|location) "
        r"(?:to|as) " + _PLACE,
        _IM + r" not in [\w .'’\-]{2,40}?[,.;]? (?:" + _IM + r" )?(?:actually )?in "
        + _PLACE,
        _IM + r" (?:actually )?(?:located |based )?in " + _PLACE
        + r",? (?:and )?not (?:in )?[\w .,'’\-]{2,60}",
        _IM + r" (?:actually )?(?:located|based) in " + _PLACE,
    )
]  # fmt: skip
# The same inside a longer sentence, if that says what is wrong: "the brief was nice but
# my location is wrong I'm in Dallas Texas". It must end with the place.
_WRONG = re.compile(
    r"\b(?:(?:my|the|your) (?:city|location|place|weather) (?:is|was) "
    r"(?:\w+ )?(?:wrong|incorrect|not right)|wrong (?:city|location|place))\b"
    r".{0,30}?\b(?:" + _IM + r"|i live) in (?P<place>[^.,;:!?]{2,60}"
    r"(?:, ?[^.,;:!?]{2,30})?)\W*$",
    re.I,
)
_MORE = re.compile(r"\b(?:and|but|so|or|not|then|please|now|because)\b", re.I)
_NO_PLACE = re.compile(r"(?:an?|the|my|our|your|this|that|fear|wrong|right)\b", re.I)
_LIVES = re.compile(
    r"\W*(?:remember )?(?:that )?(?:(?:i|the user|user|they) (?:currently |now )?"
    r"lives? in|(?:my|the user['’]?s|user['’]?s) (?:home |current )*"
    r"(?:city|town|location) is(?: in)?) (?P<place>[^;:()!?]{2,80}?)[.!]?",
    re.I,
)


def heard(text: str) -> str:
    """The place in a sentence that only says where the user lives, or ""."""
    for pattern in _SAID:
        found = pattern.fullmatch(text.strip())
        if found:
            place = found["place"].strip(" ,.")
            # "My city is great" names no place; "my city is Dallas" does.
            if "in" in found.groupdict() and not found["in"] and place[0].islower():
                return ""
            if not _NO_PLACE.match(place) and len(place.split()) <= 6:
                return place
    found = _WRONG.search(text.strip())
    if found:
        place = found["place"].strip()
        # More words than a place: another request, which the model has to read.
        if not (
            _NO_PLACE.match(place) or _MORE.search(place) or len(place.split()) > 5
        ):
            return place
    return ""


def says_home(fact: str) -> str:
    """The place in a remembered fact about where the user lives, or ""."""
    found = _LIVES.fullmatch(fact.strip())
    return found["place"].strip(" ,.") if found else ""


def get() -> str:
    from ultron.server import assistant_tools

    if saved := assistant_tools._kv("home_city"):
        return saved
    for fact in assistant_tools.memory_facts(200):  # the newest first
        if place := says_home(fact):
            return place
    return os.environ.get("ULTRON_HOME_CITY", "").strip()


def save(place: str, *, sure: bool = True, fact: str = "") -> str:
    """Keep *place* as the home and drop older answers. Returns what to say; "" when
    there is no such place and the caller isn't *sure* that one was meant. *fact* is
    how they said it, when they asked to remember it in those words."""
    from ultron.server import assistant_tools, ultron_brain

    place = " ".join(place.split())[:100].strip(" ,.")
    try:
        found = ultron_brain._geocode(place)
    except Exception:  # no network: the words themselves still count
        found = {"label": place}
    if found is None:
        if not sure:
            return ""
        return f"I can't find a place called {place}. Say the city and the state."
    label = str(found["label"]) or place
    with assistant_tools._lock, assistant_tools.db() as con:
        for table, column in (("memory", "fact"), ("learned", "text")):
            rows = con.execute(f"SELECT id, {column} FROM {table}").fetchall()
            old = [(i,) for i, text in rows if says_home(str(text))]
            con.executemany(f"DELETE FROM {table} WHERE id=?", old)
        con.execute(
            "INSERT OR IGNORE INTO memory (fact, ts) VALUES (?,?)",
            (fact or f"I live in {label}", time.time()),
        )
    assistant_tools._kv("home_city", label)
    return (
        f"Got it: you live in {label}. I use that for the weather and your morning "
        "brief from now on."
    )


def forget() -> None:
    from ultron.server import assistant_tools

    assistant_tools._kv("home_city", "")


__all__ = ["forget", "get", "heard", "save", "says_home"]
