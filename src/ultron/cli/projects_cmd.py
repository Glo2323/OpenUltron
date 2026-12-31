"""``ultron projects``: the same projects, tasks and safety switches as the app."""

from __future__ import annotations

from pathlib import Path

import click

from ultron.projects import agents as agents_
from ultron.projects import commands, delegate, git, policy, registry, status


class _Said(click.Group):
    """Shows what the projects package refuses as a plain error."""

    def invoke(self, ctx: click.Context) -> object:
        try:
            return super().invoke(ctx)
        except (policy.Refused, ValueError, git.GitError) as exc:
            raise click.ClickException(str(exc)) from exc


@click.group(cls=_Said)
def projects() -> None:
    """Your projects, and the coding agents that work on them."""


@projects.command("list")
def list_() -> None:
    """All projects, with their real state."""
    for p in status.overview():
        click.echo(
            f"{p['name']}  [{p['state']}]  {p['open_tasks']} open, last active "
            f"{status.ago(p['last_activity'])}  {p['path']}"
        )


@projects.command()
@click.argument("folder", type=click.Path(exists=True, file_okay=False))
@click.option("--name", default="")
def add(folder: str, name: str) -> None:
    """Add a project. Asks before a new folder is approved."""
    path = Path(folder).resolve()
    if not policy.is_approved(path):
        policy.check_folder(path)
        click.confirm(f"Let Ultron read and change files in {path}?", abort=True)
        policy.approve_folder(path)
    project = registry.register(path, name=name)
    click.echo(f"Added {project['name']}: {', '.join(project['languages']) or '-'}")


@projects.command()
@click.argument("name", default="")
def show(name: str) -> None:
    """What is really going on in a project."""
    click.echo(status.words(status.report(registry.find(name))))


@projects.command()
@click.argument("kind", type=click.Choice(["test", "build", "lint"]))
@click.argument("name", default="")
def run(kind: str, name: str) -> None:
    """Run a project's own tests, build or checks."""
    from ultron.server.project_tools import _start_run

    policy.require("commands")
    project = registry.find(name)
    argv = project["commands"].get(kind)
    if not argv:
        raise click.ClickException(f"{project['name']} has no {kind} command.")
    result = _start_run(project, argv, kind, 1830)
    click.echo(commands.output(result))
    click.echo(result["state"])
    if result["state"] != commands.PASSED:
        raise SystemExit(1)


@projects.command()
def agents() -> None:
    """Which coding agents can take work now."""
    for agent in agents_.NAMES:
        a = agents_.check(agent)
        click.echo(f"{a['name']} {a['version']}: {'ready' if a['ready'] else a['why']}")


@projects.command()
@click.argument("agent", type=click.Choice(list(agents_.NAMES)))
@click.argument("kind", type=click.Choice(["review", "build"]))
@click.argument("request")
@click.option("--project", default="")
def ask(agent: str, kind: str, request: str, project: str) -> None:
    """Give an agent a task: ``ultron projects ask claude review "Find bugs"``."""
    chosen = registry.find(project)
    if kind == "build" and not delegate.isolated(chosen):
        click.confirm(
            f"{chosen['name']} isn't in Git, so the agent changes it directly, after a "
            "backup. Go on?",
            abort=True,
        )
    d = delegate.start(chosen, agent, kind, request)
    click.echo(f"{d['id']}: {delegate.state(d)['state']}")


@projects.command()
@click.argument("task_id", default="")
def task(task_id: str) -> None:
    """A task: the agent's words, and what Ultron checked."""
    d = delegate.find(task_id)
    d = delegate.settle(d) or d
    view = status.task_view(d)
    click.echo(
        f"{view['agent']}: {view['title']}\nState: {view['state']}. {view['why']}"
    )
    for check in view["checks"]:
        click.echo(f"Checked {check['check']}: {'ok' if check['passed'] else 'failed'}")
    for n, f in enumerate(view["findings"], 1):
        where = f"{f['file']}:{f['line'] or ''}"
        if not f.get("located"):
            where += " (that place doesn't exist)"
        click.echo(f"{n}. [{f['severity']}] {where} {f['problem']}")
    if view["agent_said"]:
        click.echo(f"\n{view['agent']} says (not checked):\n{view['agent_said']}")


@projects.command("stop-all")
def stop_all() -> None:
    """Emergency stop: end all agents and commands, and start nothing new."""
    ended = delegate.stop_everything("From the command line.")
    click.echo(
        f"Stopped {ended['agents']} agent task(s), {ended['commands']} command(s)."
    )


@projects.command()
def release() -> None:
    """Let work start again after an emergency stop."""
    policy.set_stopped(False)
    click.echo("Work may start again.")


@projects.command()
@click.argument("name", required=False)
@click.argument("mode", required=False, type=click.Choice(["allow", "ask", "deny"]))
def permissions(name: str | None, mode: str | None) -> None:
    """Show permissions, or set one: ``ultron projects permissions claude deny``."""
    if name and mode:
        if name not in policy.PERMISSIONS:
            raise click.ClickException(f"Unknown permission: {name}")
        policy.set_mode(name, mode)
    for p in policy.overview()["permissions"]:
        click.echo(f"{p['mode']:<6} {p['name']:<15} {p['title']}")


__all__ = ["projects"]
