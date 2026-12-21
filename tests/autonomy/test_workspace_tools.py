from __future__ import annotations

import os

import pytest

from ultron.autonomy.workspace_tools import WorkspaceFilesystemTool


@pytest.fixture
def workspace_tool(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    return root, WorkspaceFilesystemTool(
        root,
        project_id="prj_test",
        backup_root=tmp_path / "backups",
    )


def test_workspace_tool_creates_reads_and_atomically_replaces_files(workspace_tool):
    root, tool = workspace_tool
    written = tool.execute(
        operation="write",
        path="src/example.txt",
        content="first",
        create_dirs=True,
    )
    assert written.success
    assert (root / "src/example.txt").read_text(encoding="utf-8") == "first"

    replaced = tool.execute(operation="write", path="src/example.txt", content="second")
    assert replaced.success
    assert replaced.metadata["backup_created"]
    assert (root / "src/example.txt").read_text(encoding="utf-8") == "second"
    backups = list((tool._backup_root / "src").glob("example.txt.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "first"
    if os.name != "nt":
        assert backups[0].stat().st_mode & 0o777 == 0o600
        assert backups[0].parent.stat().st_mode & 0o777 == 0o700
        assert backups[0].parents[1].stat().st_mode & 0o777 == 0o700

    read = tool.execute(operation="read", path="src/example.txt")
    assert read.success
    assert read.content == "second"


def test_workspace_tool_rejects_traversal_sensitive_and_internal_files(
    workspace_tool, tmp_path
):
    root, tool = workspace_tool
    outside = tmp_path / "secret.txt"
    outside.write_text("not available", encoding="utf-8")
    assert not tool.execute(operation="read", path="../secret.txt").success

    (root / ".env").write_text("API_KEY=not-for-agent", encoding="utf-8")
    assert not tool.execute(operation="read", path=".env").success
    assert not tool.execute(operation="list", path=".git").success


def test_workspace_tool_never_overwrites_copy_destination(workspace_tool):
    root, tool = workspace_tool
    (root / "source.txt").write_text("source", encoding="utf-8")
    (root / "destination.txt").write_text("keep", encoding="utf-8")

    result = tool.execute(
        operation="copy", path="source.txt", destination="destination.txt"
    )

    assert not result.success
    assert (root / "destination.txt").read_text(encoding="utf-8") == "keep"


def test_workspace_tool_requires_task_approval_for_move(workspace_tool, tmp_path):
    root, tool = workspace_tool
    source = root / "source.txt"
    source.write_text("source", encoding="utf-8")

    denied = tool.execute(
        operation="move", path="source.txt", destination="renamed.txt"
    )
    assert not denied.success
    assert source.exists()

    approved = WorkspaceFilesystemTool(
        root,
        project_id="prj_approved",
        allow_destructive=True,
        backup_root=tmp_path / "backups",
    ).execute(operation="move", path="source.txt", destination="renamed.txt")
    assert approved.success
    assert not source.exists()
    assert (root / "renamed.txt").read_text(encoding="utf-8") == "source"
    backups = list((tmp_path / "backups" / "prj_approved").glob("source.txt.*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "source"


def test_workspace_tool_refuses_symlink_escape(workspace_tool, tmp_path):
    root, tool = workspace_tool
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    link = root / "outside-link.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is unavailable.")

    result = tool.execute(operation="read", path="outside-link.txt")

    assert not result.success
    assert "not available" not in result.content


def test_workspace_tool_requires_backups_outside_the_workspace(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()

    with pytest.raises(ValueError, match="outside the authorized workspace"):
        WorkspaceFilesystemTool(
            root,
            project_id="prj_test",
            backup_root=root / "autonomy-backups",
        )
