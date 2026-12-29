"""The preview of an unread mail, whatever charset its sender names."""

from __future__ import annotations

import email

import pytest

from ultron.server.ultron_brain import _preview


@pytest.mark.parametrize(
    ("charset", "encoding"),
    [
        ("iso-8859-1", "iso-8859-1"),
        ("utf-8", "utf-8"),
        ("iso-8859-8-i", "utf-8"),
        ("undefined", "utf-8"),
        ("idna", "utf-8"),
    ],
)
def test_preview_reads_any_charset(charset: str, encoding: str) -> None:
    head = f"Content-Type: text/plain; charset={charset}\r\n\r\n".encode("ascii")
    msg = email.message_from_bytes(head + "Schöne\r\nGrüße".encode(encoding))

    assert _preview(msg) == "Schöne Grüße"
