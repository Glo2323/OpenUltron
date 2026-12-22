"""Controlled, persistent OpenCode task execution commands."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import click
from filelock import FileLock, Timeout
from rich.console import Console
from rich.table import Table

from ultron.autonomy.autonomy_engine import AutonomyEngine
from ultron.autonomy.progress_reporter import ProgressReporter
from ultron.autonomy.project_worker import ProjectWorkerLease
from ultron.autonomy.task_manager import PlanValidationError, TaskManager
from ultron.autonomy.task_memory import TaskMemory
from ultron.core.paths import get_config_dir


def _memory() -> TaskMemory:
    return TaskMemory()


def _manager(memory: TaskMemory) -> TaskManager:
    configured = os.environ.get("ULTRON_AUTONOMY_ALLOWED_ROOTS", "").strip()
    roots = (
        [part for part in configured.split(os.pathsep) if part.strip()]
        if configured
        else None
    )
    return TaskManager(memory, allowed_roots=roots)


@click.group("autonomy")
def autonomy() -> None:
    """Manage explicitly authorized, verified development task plans."""


@autonomy.command("create")
@click.argument(
    "plan_file", type=click.Path(exists=True, dir_okay=False, path_type=Path)
)
def autonomy_create(plan_file: Path) -> None:
    """Import a JSON project plan as a draft; this does not execute it."""
    console = Console()
    memory = _memory()
    try:
        project = _manager(memory).import_plan(plan_file)
        tasks = memory.get_tasks(project.id)
        console.print(f"[green]Imported draft project {project.id}[/green]")
        console.print(f"Objective: {project.objective}", markup=False)
        console.print(f"Workspace: {project.workspace}", markup=False)
        console.print(f"Model: {project.model}", markup=False)
        console.print(f"Execution agent: {project.agent}", markup=False)
        console.print(
            f"Tasks: {len(tasks)}; execution call limit: {project.max_opencode_calls}"
        )
        console.print(f"Worker memory cap: {project.max_memory_mb} MB")
        console.print(
            "No work will run until you review the plan and use "
            f"[bold]ultron autonomy authorize {project.id}[/bold]."
        )
    except PlanValidationError as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        memory.close()


@autonomy.command("authorize")
@click.argument("project_id")
def autonomy_authorize(project_id: str) -> None:
    """Review and authorize the exact imported plan."""
    console = Console()
    memory = _memory()
    try:
        project = memory.get_project(project_id)
        if project is None:
            raise click.ClickException(f"Project not found: {project_id}")
        tasks = memory.get_tasks(project_id)
        if project.status != "draft":
            raise click.ClickException(f"Project is {project.status}, not a draft.")
        console.print(f"[bold]Objective:[/bold] {project.objective}", markup=False)
        console.print(f"[bold]Workspace:[/bold] {project.workspace}", markup=False)
        console.print(f"[bold]Model:[/bold] {project.model}", markup=False)
        console.print(
            f"[bold]Execution agent:[/bold] {project.agent}", markup=False
        )
        console.print(
            f"[bold]Execution call limit:[/bold] {project.max_opencode_calls}"
        )
        console.print(
            f"[bold]Runtime limit:[/bold] {project.max_runtime_seconds}s"
        )
        console.print(f"[bold]Worker memory cap:[/bold] {project.max_memory_mb} MB")
        console.print("[bold]Authorized tasks:[/bold]")
        for task in tasks:
            gate = " [needs separate approval]" if task.requires_approval else ""
            console.print(
                f"  • {task.id} / {task.task_key}: {task.title}{gate}",
                markup=False,
            )
            console.print(f"    Prompt: {task.prompt}", markup=False, highlight=False)
            console.print(
                "    Dependencies: "
                + (", ".join(task.dependencies) if task.dependencies else "none"),
                markup=False,
            )
            if task.browser_hosts:
                console.print(
                    "    Read-only browser hosts: " + ", ".join(task.browser_hosts),
                    markup=False,
                )
            console.print(
                "    Verification argv: "
                + json.dumps(task.verification, ensure_ascii=False),
                markup=False,
                highlight=False,
            )
            console.print(
                f"    Timeout: {task.timeout_seconds}s; attempts: "
                f"{task.max_attempts}; retry-safe: {task.retry_safe}",
                markup=False,
            )
        if not click.confirm(
            "Authorize this exact plan for local execution?",
            default=False,
            abort=False,
        ):
            console.print("[yellow]Project remains a draft.[/yellow]")
            return
        project = _manager(memory).authorize_project(project_id)
        console.print(f"[green]Project {project.id} authorized.[/green]")
        if project.agent == "native_react":
            console.print(
                "Native mode uses workspace-confined file tools and loopback "
                "inference. Configured limits are recorded in the report."
            )
        else:
            console.print(
                "OpenCode permissions are not auto-accepted. Model providers must be "
                "on the local/free allow-list; configured limits are recorded "
                "in the report."
            )
    finally:
        memory.close()


@autonomy.command("list")
def autonomy_list() -> None:
    """List stored autonomy projects."""
    console = Console()
    memory = _memory()
    try:
        projects = memory.list_projects()
        if not projects:
            console.print("[dim]No autonomy projects found.[/dim]")
            return
        table = Table(title="Autonomy Projects")
        table.add_column("ID", style="cyan")
        table.add_column("Status")
        table.add_column("Execution calls")
        table.add_column("Objective", max_width=60)
        for project in projects:
            table.add_row(
                project.id,
                project.status,
                f"{project.opencode_calls}/{project.max_opencode_calls}",
                project.objective,
            )
        console.print(table)
    finally:
        memory.close()


@autonomy.command("status")
@click.argument("project_id")
def autonomy_status(project_id: str) -> None:
    """Print a status report generated from persisted execution evidence."""
    console = Console()
    memory = _memory()
    try:
        reporter = ProgressReporter(memory)
        report_path = reporter.write(project_id)
        console.print(
            reporter.render_markdown(project_id),
            markup=False,
            highlight=False,
        )
        console.print(f"\nReport saved: {report_path}", markup=False)
    except KeyError as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        memory.close()


@autonomy.command("worker")
@click.argument("project_id")
@click.option(
    "--max-tasks",
    default=10,
    type=click.IntRange(1, 100),
    show_default=True,
    help="Maximum task executions in this worker run.",
)
@click.option(
    "--max-runtime-seconds",
    default=None,
    type=click.IntRange(30, 86400),
    help="Per-process runtime cap; cannot exceed the plan's configured cap.",
)
def autonomy_worker(
    project_id: str, max_tasks: int, max_runtime_seconds: int | None
) -> None:
    """Run consecutively in the foreground until done, approval, stop, or a limit."""
    console = Console()
    if not re.fullmatch(r"prj_[0-9a-f]{12}", project_id):
        raise click.ClickException("Invalid project ID.")
    memory = _memory()
    lock_path = get_config_dir() / "autonomy-locks" / f"{project_id}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(lock_path), timeout=0)
    try:
        lock.acquire()
    except Timeout as exc:
        memory.close()
        raise click.ClickException(
            f"Another worker is already active for project {project_id}."
        ) from exc

    try:
        project = memory.get_project(project_id)
        if project is None:
            raise click.ClickException(f"Project not found: {project_id}")
        if project.status != "authorized":
            raise click.ClickException(
                f"Project is {project.status}; it must be authorized and resumed first."
            )
        timeout = min(
            max_runtime_seconds or project.max_runtime_seconds,
            project.max_runtime_seconds,
        )
        engine = AutonomyEngine(_manager(memory))
        with ProjectWorkerLease(memory, project_id):
            recovered = memory.recover_interrupted_tasks(project_id)
            if recovered:
                console.print(
                    f"[yellow]Recovered {recovered} interrupted task(s) to "
                    "approval-required; "
                    "unknown outcomes will not be replayed automatically.[/yellow]"
                )
            console.print(
                f"[green]Worker started for {project_id}[/green] "
                f"(max {max_tasks} attempts, timeout {timeout}s, "
                f"memory cap {project.max_memory_mb} MB). "
                "Use Ctrl+C for a graceful stop; task approval prompts are "
                "never bypassed."
            )
            try:
                result = engine.run(
                    project_id,
                    max_tasks=max_tasks,
                    max_runtime_seconds=max_runtime_seconds,
                    continuous=True,
                )
            except KeyboardInterrupt:
                console.print(
                    "\n[yellow]Stop requested. The current bounded task may finish "
                    "before the worker exits; its outcome is saved.[/yellow]"
                )
                raise click.Abort()
        color = "green" if result.status == "completed" else "yellow"
        console.print(f"[{color}]{result.message}[/{color}]")
        if result.report_path:
            console.print(f"Status report: {result.report_path}", markup=False)
    finally:
        lock.release()
        memory.close()


@autonomy.command("approve-task")
@click.argument("project_id")
@click.argument("task_id")
def autonomy_approve_task(project_id: str, task_id: str) -> None:
    """Approve one task that was explicitly gated in the project plan."""
    memory = _memory()
    try:
        task = _manager(memory).approve_task(project_id, task_id)
        click.echo(
            f"Approved {task.task_key} ({task.id}); restart the worker to continue."
        )
    except (KeyError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        memory.close()


@autonomy.command("pause")
@click.argument("project_id")
def autonomy_pause(project_id: str) -> None:
    """Pause a worker at its next task boundary."""
    memory = _memory()
    try:
        _manager(memory).pause(project_id)
        click.echo(
            "Pause recorded. An in-flight task may run until its timeout."
        )
    except (KeyError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        memory.close()


@autonomy.command("resume")
@click.argument("project_id")
def autonomy_resume(project_id: str) -> None:
    """Resume a paused project; the worker is a separate foreground process."""
    memory = _memory()
    try:
        _manager(memory).resume(project_id)
        click.echo("Project resumed. Start `ultron autonomy worker` to continue.")
    except (KeyError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        memory.close()


@autonomy.command("stop")
@click.argument("project_id")
def autonomy_stop(project_id: str) -> None:
    """Stop a project at its next task boundary; stopped projects cannot resume."""
    memory = _memory()
    try:
        _manager(memory).stop(project_id)
        click.echo(
            "Stop recorded. An in-flight task may finish before the worker exits."
        )
    except (KeyError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        memory.close()


__all__ = ["autonomy"]
