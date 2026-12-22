from __future__ import annotations

from ultron.server import assistant_tools


def test_local_filesystem_creates_and_reads_desktop_text_without_overwrite(
    tmp_path, monkeypatch
):
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr(assistant_tools, "_desktop_root", lambda: desktop)

    created = assistant_tools.run(
        "local_filesystem",
        {"operation": "mkdir", "path": "Ultron_Independence_Test"},
        "Create a folder on my Desktop named Ultron_Independence_Test.",
    )
    written = assistant_tools.run(
        "local_filesystem",
        {
            "operation": "write_new",
            "path": "Desktop/Ultron_Independence_Test/proof.txt",
            "content": "Filesystem tool verified.",
        },
        "Create proof.txt with this text.",
    )
    read = assistant_tools.run(
        "local_filesystem",
        {"operation": "read", "path": "Ultron_Independence_Test/proof.txt"},
        "Read proof.txt back and verify it.",
    )

    assert "Created Desktop folder" in created
    assert "Created Desktop text file" in written
    assert read["untrusted"] == "a Desktop text file"
    assert read["data"] == {
        "path": "Ultron_Independence_Test/proof.txt",
        "content": "Filesystem tool verified.",
    }

    no_overwrite = assistant_tools.run(
        "local_filesystem",
        {
            "operation": "write_new",
            "path": "Ultron_Independence_Test/proof.txt",
            "content": "replace it",
        },
        "Write a new file.",
    )
    assert "was not overwritten" in no_overwrite
    assert (
        (desktop / "Ultron_Independence_Test" / "proof.txt").read_text(
            encoding="utf-8"
        )
        == "Filesystem tool verified."
    )


def test_local_filesystem_refuses_traversal_and_sensitive_names(tmp_path, monkeypatch):
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr(assistant_tools, "_desktop_root", lambda: desktop)

    traversal = assistant_tools.run(
        "local_filesystem",
        {"operation": "mkdir", "path": "../outside"},
        "Create a folder.",
    )
    sensitive = assistant_tools.run(
        "local_filesystem",
        {
            "operation": "write_new",
            "path": ".env",
            "content": "not a credential",
        },
        "Create a file.",
    )

    assert "relative Desktop path" in traversal
    assert "sensitive files" in sensitive
    assert not (tmp_path / "outside").exists()
    assert not (desktop / ".env").exists()


def test_local_filesystem_tool_is_offered_to_regular_brain():
    from ultron.server import ultron_brain

    tool = next(
        tool
        for tool in assistant_tools.TOOLS
        if tool["function"]["name"] == "local_filesystem"
    )
    assert tool["function"]["parameters"]["properties"]["operation"]["enum"] == [
        "mkdir",
        "write_new",
        "read",
    ]
    assert "local_filesystem" in {
        item["function"]["name"] for item in ultron_brain._tools()
    }
    assert {
        item["function"]["name"] for item in ultron_brain._local_tools()
    } == {"local_filesystem"}


def test_harmless_local_filesystem_task_runs_through_brain_tool_dispatch(
    tmp_path, monkeypatch
):
    from ultron import owner_lock
    from ultron.server import ultron_brain

    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr(assistant_tools, "_desktop_root", lambda: desktop)
    monkeypatch.setattr(owner_lock, "allowed", lambda _name: True)
    monkeypatch.setattr(ultron_brain, "log_action", lambda *_args: None)

    created = ultron_brain._run_tool(
        "harmless-e2e",
        "local_filesystem",
        {"operation": "mkdir", "path": "Ultron_Harmless_E2E"},
        "Create a folder on my Desktop named Ultron_Harmless_E2E.",
    )
    written = ultron_brain._run_tool(
        "harmless-e2e",
        "local_filesystem",
        {
            "operation": "write_new",
            "path": "Ultron_Harmless_E2E/proof.txt",
            "content": "Created through Ultron's normal local tool dispatcher.",
        },
        "Create proof.txt with this harmless text.",
    )
    read = ultron_brain._run_tool(
        "harmless-e2e",
        "local_filesystem",
        {"operation": "read", "path": "Ultron_Harmless_E2E/proof.txt"},
        "Read proof.txt and verify its contents.",
    )

    assert "Created Desktop folder" in created
    assert "Created Desktop text file" in written
    assert "Created through Ultron's normal local tool dispatcher." in read
    assert (
        desktop / "Ultron_Harmless_E2E" / "proof.txt"
    ).read_text(encoding="utf-8") == (
        "Created through Ultron's normal local tool dispatcher."
    )


def test_local_filesystem_audit_omits_file_contents(monkeypatch):
    from ultron.server import ultron_brain

    logged = {}
    monkeypatch.setattr(
        ultron_brain,
        "_run_tool_raw",
        lambda *_args: "UNTRUSTED DATA: private test content",
    )
    monkeypatch.setattr(
        ultron_brain,
        "log_action",
        lambda _conv, _name, args, result: logged.update(args=args, result=result),
    )

    output = ultron_brain._run_tool(
        "local-filesystem-audit-test",
        "local_filesystem",
        {"operation": "read", "path": "notes.txt"},
        "Read notes.txt.",
    )

    assert "private test content" in output
    assert logged["result"] == (
        "Read Desktop text file; contents omitted from audit."
    )

    logged.clear()
    ultron_brain._run_tool(
        "local-filesystem-audit-test",
        "local_filesystem",
        {
            "operation": "write_new",
            "path": "proof.txt",
            "content": "private test content",
        },
        "Write a new file.",
    )
    assert logged["args"]["content"].startswith("[omitted;")
    assert "private test content" not in logged["args"]["content"]
