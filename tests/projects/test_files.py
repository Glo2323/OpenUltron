import json
import os
import zipfile

import pytest

from ultron.projects import files, policy


def test_only_approved_folders(work, tmp_path):
    outside = tmp_path / "other.txt"
    outside.write_text("x")
    system = "C:/Windows/win.ini" if os.name == "nt" else "/etc/passwd"
    for value in (outside, work / ".." / "other.txt", system):
        with pytest.raises(files.FileError, match="approved"):
            files.locate(value)
    with pytest.raises(files.FileError, match="full path"):
        files.locate("notes.txt")
    assert files.locate("notes.txt", base=work) == work / "notes.txt"


@pytest.mark.skipif(os.name == "nt", reason="links need rights on Windows")
def test_a_link_cannot_lead_out(work, tmp_path):
    (tmp_path / "secret").mkdir()
    (work / "link").symlink_to(tmp_path / "secret")
    with pytest.raises(files.FileError, match="approved"):
        files.locate(work / "link" / "a.txt")


@pytest.mark.parametrize("name", [".env", "id_rsa", ".git/config"])
def test_secrets_and_git_data_are_left_alone(work, name):
    with pytest.raises(files.FileError):
        files.locate(work / name)


def test_ordinary_code_names_are_not_secrets(work):
    assert files.locate(work / "tokenizer.py")


def test_write_never_replaces_silently_and_can_be_undone(work):
    path = work / "a.txt"
    files.write(path, "one")
    with pytest.raises(files.FileError, match="already exists"):
        files.write(path, "two")
    files.replace_text(path, "one", "two")
    assert path.read_text() == "two"
    files.undo()
    assert path.read_text() == "one"
    files.undo()
    assert not path.exists()
    with pytest.raises(files.FileError, match="no change"):
        files.undo()


def test_replace_text_needs_exactly_one_match(work):
    path = work / "a.txt"
    path.write_text("x x")
    with pytest.raises(files.FileError, match="2 times"):
        files.replace_text(path, "x", "y")


def test_delete_goes_to_the_bin(work):
    (work / "old").mkdir()
    (work / "old" / "a.txt").write_text("keep me")
    files.delete(work / "old")
    assert not (work / "old").exists()
    files.undo()
    assert (work / "old" / "a.txt").read_text() == "keep me"


def test_a_whole_approved_folder_is_never_deleted_or_moved(work):
    for act in (files.delete, lambda p: files.move(p, work / "x")):
        with pytest.raises(files.FileError, match="whole approved"):
            act(work)


def test_organize_is_all_or_nothing(work, monkeypatch):
    for n in "abc":
        (work / f"{n}.txt").write_text(n)
    moves = [(work / f"{n}.txt", work / "docs" / f"{n}.txt") for n in "abc"]
    real, calls = files.shutil.move, []

    def failing(source, target):
        calls.append(source)
        if len(calls) == 3:
            raise OSError("disk full")
        return real(source, target)

    monkeypatch.setattr(files.shutil, "move", failing)
    with pytest.raises(files.FileError, match="put everything back"):
        files.organize(moves)
    monkeypatch.undo()
    assert (work / "a.txt").exists() and (work / "b.txt").exists()


def test_organize_and_undo(work):
    (work / "a.txt").write_text("a")
    files.organize([(work / "a.txt", work / "docs" / "a.txt")])
    assert (work / "docs" / "a.txt").exists()
    assert "1 item back" in files.undo()
    assert (work / "a.txt").exists()


def test_undo_needs_the_folder_still_approved(work):
    files.write(work / "a.txt", "a")
    policy.revoke_folder(work)
    with pytest.raises(files.FileError, match="no longer"):
        files.undo()


def test_search_and_listing(work):
    (work / "node_modules").mkdir()
    (work / "node_modules" / "x.js").write_text("needle")
    (work / "a.py").write_text("first\nthe Needle here\n")
    assert files.search(work, text="needle") == ["a.py:2: the Needle here"]
    assert files.search(work, name="A.P") == ["a.py"]
    assert files.listing(work) == ["node_modules/", "a.py"]


def test_backup_leaves_out_dependencies_and_secrets(work):
    (work / "p" / "node_modules").mkdir(parents=True)
    (work / "p" / "node_modules" / "x.js").write_text("x")
    (work / "p" / ".env").write_text("KEY=1")
    (work / "p" / "a.py").write_text("a")
    with zipfile.ZipFile(files.backup(work / "p")) as z:
        assert z.namelist() == ["a.py"]


def test_history_survives_a_cut_off_line(work, home):
    files.write(work / "a.txt", "a")
    journal = files._history() / "journal.jsonl"
    with journal.open("a") as f:
        f.write('{"id": "x", "op"')
    assert [e["op"] for e in files.history()] == ["write"]
    assert json.loads(journal.read_text().splitlines()[0])["op"] == "write"
