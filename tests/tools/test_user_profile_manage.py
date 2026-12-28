from __future__ import annotations

import io
import locale
from pathlib import Path

import pytest


@pytest.fixture
def user_file(tmp_path: Path) -> Path:
    p = tmp_path / "USER.md"
    p.write_text("## User Profile\n\n- Name: Alice\n")
    return p


def test_user_read(user_file: Path):
    from ultron.tools.user_profile_manage import UserProfileManageTool

    tool = UserProfileManageTool(user_path=user_file)
    result = tool.execute(action="read")
    assert "Alice" in result.content


def test_user_add(user_file: Path):
    from ultron.tools.user_profile_manage import UserProfileManageTool

    tool = UserProfileManageTool(user_path=user_file)
    result = tool.execute(action="add", entry="Role: Engineer")
    assert result.success
    assert "Engineer" in user_file.read_text()


def test_user_update(user_file: Path):
    from ultron.tools.user_profile_manage import UserProfileManageTool

    tool = UserProfileManageTool(user_path=user_file)
    result = tool.execute(action="update", entry="Name: Alice", new_entry="Name: Bob")
    assert result.success
    assert "Bob" in user_file.read_text()
    assert "Alice" not in user_file.read_text()


@pytest.fixture
def windows_encoding(monkeypatch: pytest.MonkeyPatch) -> None:
    """Text files default to cp1252, as on many Windows PCs, on every OS."""
    real_open = io.open

    def cp1252_open(file, mode="r", buffering=-1, encoding=None, *args, **kwargs):
        if "b" not in mode and encoding in (None, "locale"):
            encoding = "cp1252"
        return real_open(file, mode, buffering, encoding, *args, **kwargs)

    monkeypatch.setattr(io, "open", cp1252_open)
    monkeypatch.setattr(locale, "getpreferredencoding", lambda *_: "cp1252")


@pytest.mark.parametrize(
    "text", ["Likes \u2615", "\u0928\u092e\u0938\u094d\u0924\u0947"]
)
@pytest.mark.parametrize("action", ["add", "update"])
def test_text_outside_the_system_encoding_keeps_the_file(
    user_file: Path, windows_encoding: None, action: str, text: str
):
    from ultron.tools.user_profile_manage import UserProfileManageTool

    tool = UserProfileManageTool(user_path=user_file)
    tool.execute(action="add", entry="an old fact")
    before = user_file.read_text(encoding="utf-8")
    result = (
        tool.execute(action="add", entry=text)
        if action == "add"
        else tool.execute(action="update", entry="an old fact", new_entry=text)
    )
    assert result.success
    after = user_file.read_text(encoding="utf-8")
    assert text in after
    assert before.splitlines()[0] in after
    assert text in tool.execute(action="read").content


def test_half_an_emoji_keeps_the_file(user_file: Path):
    from ultron.tools.user_profile_manage import UserProfileManageTool

    before = user_file.read_text(encoding="utf-8").rstrip()
    result = UserProfileManageTool(user_path=user_file).execute(
        action="add", entry="hi \ud83d"
    )
    assert result.success
    assert user_file.read_text(encoding="utf-8") == before + "\n- hi ?\n"


@pytest.mark.parametrize("params", [{}, {"entry": ""}, {"entry": "  "}])
@pytest.mark.parametrize("action", ["remove", "update"])
def test_a_blank_entry_changes_nothing(user_file: Path, action: str, params: dict):
    from ultron.tools.user_profile_manage import UserProfileManageTool

    before = user_file.read_bytes()
    result = UserProfileManageTool(user_path=user_file).execute(
        action=action, new_entry="x", **params
    )
    assert not result.success
    assert user_file.read_bytes() == before


def test_a_file_from_an_older_version_is_kept_and_becomes_utf8(
    user_file: Path, windows_encoding: None
):
    from ultron.tools.user_profile_manage import UserProfileManageTool

    user_file.write_bytes("- Owns a caf\u00e9\n".encode("cp1252"))
    tool = UserProfileManageTool(user_path=user_file)
    assert "caf\u00e9" in tool.execute(action="read").content
    assert tool.execute(action="add", entry="new").success
    assert user_file.read_text(encoding="utf-8") == "- Owns a caf\u00e9\n- new\n"
