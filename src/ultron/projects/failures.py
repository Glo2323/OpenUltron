"""What kind of failure this is, and what usually helps.

A failed command isn't a failed task. The kind decides what is tried next, so a
missing database isn't "repaired" in the code and the same thing isn't tried twice.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple


class Failure(NamedTuple):
    kind: str
    detail: str  # the line that says it
    about: str  # what is missing or in the way: a package, a port, a setting


MISSING_PROGRAM, MISSING_PACKAGE = "missing_program", "missing_package"
PORT, SERVICE, LOGIN = "port_in_use", "service_down", "login_refused"
NO_TABLES, SETTING = "database_not_set_up", "missing_setting"
RIGHTS, CODE, TESTS = "no_permission", "code_error", "tests_failed"
TIMEOUT, LOST, UNKNOWN = "timed_out", "lost", "unknown"

# The first that fits wins, so what causes other errors stands first.
_SIGNS: list[tuple[str, str]] = [
    (LOGIN, r"password authentication failed for user \"?(?P<about>[\w.\-]+)|28P01|"
            r"\bP1000\b|Access denied for user|SASL.*(?:password|SCRAM)|"
            r"Authentication failed against database|WRONGPASS|NOAUTH"),
    (LOGIN, r"role \"(?P<about>[^\"]+)\" does not exist"),
    (NO_TABLES, r"relation \"(?P<about>[^\"]+)\" does not exist|no such table: (?P<b>\w+)|"
                r"\bP2021\b|\b42P01\b|database \"(?P<c>[^\"]+)\" does not exist|\bP1003\b"),
    (PORT, r"listen EACCES.*?:(?P<e>\d{2,5})\b|WinError 10013|EADDRINUSE.*?(?P<about>\d{2,5})\b|address already in use.*?(?P<b>\d{2,5})?$|"
           r"WinError 10048|port (?P<c>\d{2,5}) is (?:already )?(?:in use|taken|allocated)"),
    (SERVICE, r"ECONNREFUSED\s*(?P<about>[\w.:\[\]]*:\d+)?|connection refused|"
              r"Can't reach database server(?: at `?(?P<b>[^`\s]+))?|\bP1001\b|"
              r"could not connect to server|WinError 10061|"
              r"failed to connect to the docker API|docker daemon"),
    (MISSING_PACKAGE, r"Cannot find (?:module|package) '(?P<about>[^'./\\][^']*)'|"
                      r"ModuleNotFoundError: No module named '(?P<b>[\w.]+)'|No module named (?P<d>[\w.]+)\s*$|"
                      r"Failed to resolve import \"(?P<c>[^\"./][^\"]*)\"|"
                      r"node_modules missing|Local package\.json exists, but node_modules"),
    (MISSING_PROGRAM, r"'(?P<about>[\w.\-]+)' is not recognized as an internal|"
                      r"(?:sh|bash|cmd)?:? ?(?:\d+: )?(?P<b>[\w.\-]+): (?:command )?not found|"
                      r"The term '(?P<c>[^']+)' is not recognized"),
    (SETTING, r"(?:Missing|Undefined)(?: required)? (?:env\w*|environment)(?: var\w*)?:? "
              r"[\"'`]?(?P<about>[A-Z][A-Z0-9_]{2,})|"
              r"(?P<b>[A-Z][A-Z0-9]*_[A-Z0-9_]+)[\"'`]? (?:is|was) (?:not set|required|missing"
              r"|undefined|not defined)|Environment variable not found: (?P<c>\w+)|"
              r"KeyError: '(?P<d>[A-Z][A-Z0-9_]{2,})'"),
    (RIGHTS, r"\bEACCES\b|\bEPERM\b|Permission denied|Access is denied|WinError 5\b"),
    (CODE, r"(?:Syntax|Type|Reference|Range|Name|Attribute|Import|Indentation|Value|Index|"
           r"Key|ZeroDivision)Error\b|error TS\d+|\bTraceback \(most recent|"
           r"Transform failed|Build failed|error\[E\d+\]|Cannot find module '[./\\]"),
]  # fmt: skip
_COMPILED = [(kind, re.compile(sign, re.I | re.M)) for kind, sign in _SIGNS]
# These mean something is wrong even while the program goes on.
SERIOUS = {LOGIN, NO_TABLES, PORT, SERVICE, MISSING_PACKAGE, SETTING, CODE}

ADVICE = {
    MISSING_PROGRAM: "Use another program or one of the built-in commands.",
    MISSING_PACKAGE: "Install the packages the project itself lists.",
    PORT: "Find out who uses the port. Stop it only when it belongs to this project.",
    SERVICE: "Start the service the program needs, such as its database.",
    LOGIN: "See which database answers there, then compare the login with its own.",
    NO_TABLES: "Run the project's own database migration.",
    SETTING: "Compare the settings file with the example file.",
    RIGHTS: "Check whether another program holds the file.",
    CODE: "Read the named file and line, then change the code.",
    TESTS: "Read the first failing test, then decide whether the code or the test is wrong.",
    TIMEOUT: "Look at the last output for what it was waiting for.",
    LOST: "Run it once more.",
    UNKNOWN: "Read the end of the output and the files it names.",
}


def find(output: str) -> Failure | None:
    """The first known sign of trouble in some output."""
    for kind, sign in _COMPILED:
        match = sign.search(output)
        if match:
            about = next((v for v in match.groupdict().values() if v), "")
            start = output.rfind("\n", 0, match.start()) + 1
            line = output[start:].split("\n", 1)[0].strip()
            if line.startswith("Traceback"):  # the reason stands at its end
                ends = re.findall(
                    r"^[\w.]+(?:Error|Exception|Exit)\b.*", output[start:], re.M
                )
                line = ends[0].strip() if ends else line
            return Failure(kind, line[:300], about)
    return None


def of_run(run: dict[str, Any], output: str) -> Failure:
    """Why a finished command failed."""
    if run["state"] in ("timed_out", "lost"):
        return Failure(run["state"], run["note"], "")
    found = find(output)
    if found and (found.kind != CODE or run["kind"] != "test"):
        return found
    if run["kind"] == "test":
        lines = [x.strip() for x in output.splitlines() if x.strip()]
        bad = next(
            (x for x in lines if re.search(r"\bfail(ed|ure|s)?\b|✗|×|^E  ", x, re.I)),
            "",
        )
        detail = bad or (found.detail if found else "") or (lines[-1] if lines else "")
        return Failure(TESTS, detail[:300] or "They gave no output.", "")
    last = next((x.strip() for x in reversed(output.splitlines()) if x.strip()), "")
    return Failure(UNKNOWN, last[:300] or run["note"], "")


__all__ = ["ADVICE", "SERIOUS", "Failure", "find", "of_run"]
