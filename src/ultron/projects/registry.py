"""The projects Ultron knows: what they are, how to test them, what to remember."""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

import tomllib

from ultron.projects import git, policy
from ultron.projects.store import ProjectStore, default_store, new_id

_LANGUAGES = {
    ".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript",
    ".jsx": "JavaScript", ".rs": "Rust", ".go": "Go", ".java": "Java", ".kt": "Kotlin",
    ".cs": "C#", ".cpp": "C++", ".c": "C", ".swift": "Swift", ".rb": "Ruby",
    ".php": "PHP", ".dart": "Dart", ".lua": "Lua", ".gd": "GDScript", ".html": "HTML",
    ".vue": "Vue", ".svelte": "Svelte",
}  # fmt: skip
_FRAMEWORKS = {
    "react": "React", "next": "Next.js", "vue": "Vue", "svelte": "Svelte",
    "@angular/core": "Angular", "express": "Express", "electron": "Electron",
    "vite": "Vite", "@tauri-apps/api": "Tauri", "react-native": "React Native",
    "fastapi": "FastAPI", "django": "Django", "flask": "Flask", "pytest": "pytest",
    "torch": "PyTorch", "pygame": "pygame", "streamlit": "Streamlit", "discord.py":
    "discord.py", "axum": "Axum", "bevy": "Bevy", "tokio": "Tokio",
}  # fmt: skip
_TOOLS = {
    "Dockerfile": "Docker", "docker-compose.yml": "Docker Compose", "uv.lock": "uv",
    "package-lock.json": "npm", "pnpm-lock.yaml": "pnpm", "yarn.lock": "Yarn",
    "Cargo.toml": "Cargo", "go.mod": "Go modules", "Makefile": "Make",
    "tsconfig.json": "TypeScript", ".github/workflows": "GitHub Actions",
    "render.yaml": "Render", "vercel.json": "Vercel",
}  # fmt: skip
MARKERS = (
    ".git", "package.json", "pyproject.toml", "Cargo.toml", "go.mod", "pom.xml",
    "requirements.txt", "project.godot", "composer.json",
)  # fmt: skip
FACT_KINDS = (
    "objective", "note", "decision", "problem", "solution", "blocker", "milestone",
    "preference",
)  # fmt: skip


class RegistryError(ValueError):
    """A project request that can't be done as asked. The text is for the user."""


# -- detection ---------------------------------------------------------------------


def _json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _python(folder: Path) -> list[str]:
    """How this project starts Python: its own environment first."""
    for relative in (".venv/Scripts/python.exe", ".venv/bin/python"):
        if (folder / relative).exists():
            return [relative]
    if (folder / "uv.lock").exists():
        return ["uv", "run", "--no-sync", "python"]
    return ["python" if os.name == "nt" else "python3"]


def _commands(folder: Path) -> dict[str, list[str]]:
    """Test, build, lint and dev commands the project itself declares."""
    found: dict[str, list[str]] = {}
    scripts = _json(folder / "package.json").get("scripts")
    if isinstance(scripts, dict):
        runner = "npm"
        if (folder / "pnpm-lock.yaml").exists():
            runner = "pnpm"
        elif (folder / "yarn.lock").exists():
            runner = "yarn"
        for kind, names in {
            "test": ("test",),
            "build": ("build",),
            "lint": ("lint", "typecheck"),
            "dev": ("dev", "start", "serve"),
        }.items():
            name = next((n for n in names if isinstance(scripts.get(n), str)), "")
            if name and "no test specified" not in scripts[name]:
                found[kind] = [runner, "run", name]
    project = _toml(folder / "pyproject.toml")
    has_tests = any((folder / t).is_dir() for t in ("tests", "test")) or any(
        folder.glob("test_*.py")
    )
    python_files = (folder / "pyproject.toml").exists() or any(folder.glob("*.py"))
    tool = project.get("tool") if isinstance(project.get("tool"), dict) else {}
    if "test" not in found and (
        "pytest" in tool
        or (folder / "pytest.ini").exists()
        or (has_tests and python_files)
    ):
        found["test"] = [*_python(folder), "-m", "pytest", "-q"]
    if "lint" not in found and ("ruff" in tool or (folder / "ruff.toml").exists()):
        found["lint"] = [*_python(folder), "-m", "ruff", "check", "."]
    if (folder / "Cargo.toml").exists():
        found.setdefault("test", ["cargo", "test"])
        found.setdefault("build", ["cargo", "build"])
    if (folder / "go.mod").exists():
        found.setdefault("test", ["go", "test", "./..."])
        found.setdefault("build", ["go", "build", "./..."])
    if any(folder.glob("*.sln")) or any(folder.glob("*.csproj")):
        found.setdefault("test", ["dotnet", "test"])
        found.setdefault("build", ["dotnet", "build"])
    if (folder / "pom.xml").exists():
        found.setdefault("test", ["mvn", "-q", "test"])
    return found


def detect(folder: Path) -> dict[str, Any]:
    """Languages, frameworks, tools and commands, from the files themselves."""
    from ultron.projects.files import walk

    counts = Counter(
        _LANGUAGES[p.suffix.lower()]
        for p in walk(folder, limit=8000)
        if p.suffix.lower() in _LANGUAGES
    )
    package = _json(folder / "package.json")
    names: set[str] = set()
    for key in ("dependencies", "devDependencies"):
        if isinstance(package.get(key), dict):
            names |= {str(n).lower() for n in package[key]}
    python = _toml(folder / "pyproject.toml").get("project")
    wanted = python.get("dependencies") if isinstance(python, dict) else []
    try:
        wanted = [
            *(wanted or []),
            *(folder / "requirements.txt").read_text(encoding="utf-8").splitlines(),
        ]
    except (OSError, UnicodeDecodeError):
        pass
    for line in wanted or []:
        match = re.match(r"\s*([A-Za-z0-9_.\-]+)", str(line))
        if match:
            names.add(match[1].lower())
    cargo = _toml(folder / "Cargo.toml").get("dependencies")
    names |= {str(n).lower() for n in cargo} if isinstance(cargo, dict) else set()
    return {
        "languages": [name for name, _ in counts.most_common(5)],
        "frameworks": sorted({_FRAMEWORKS[n] for n in names if n in _FRAMEWORKS}),
        "tools": [t for f, t in _TOOLS.items() if (folder / f).exists()],
        "commands": _commands(folder),
        "repository": git.remote(folder) if git.is_repo(folder) else "",
    }


# -- registry ----------------------------------------------------------------------


def register(
    value: str | Path,
    *,
    name: str = "",
    objective: str = "",
    store: ProjectStore | None = None,
) -> dict[str, Any]:
    """Add a folder. Its place must have been approved by the user before."""
    store = store or default_store()
    folder = Path(value).expanduser().resolve()
    if not folder.is_dir():
        raise RegistryError(f"There is no folder {folder}.")
    if not policy.is_approved(folder):
        raise RegistryError(f"{folder} isn't in a folder you approved.")
    known = store.rows("projects", "path=?", (str(folder),))
    if known:
        return known[0]
    now = time.time()
    project_id = new_id("p")
    store.insert(
        "projects",
        id=project_id,
        name=_free_name(name.strip()[:80] or folder.name, store),
        path=str(folder),
        objective=objective.strip()[:1000],
        head=git.head(folder) if git.is_repo(folder) else "",
        branch=git.try_git(folder, "branch", "--show-current"),
        created=now,
        updated=now,
        last_activity=now,
        **detect(folder),
    )
    store.record(project_id, "user", "added", f"Added {folder.name}.")
    return store.get("projects", project_id) or {}


def create(name: str, store: ProjectStore | None = None) -> dict[str, Any]:
    """A new, empty project in the first approved folder, with Git, so that every
    later step can be taken back."""
    folder = policy.folders()[0] if policy.folders() else None
    if folder is None:
        raise RegistryError("Tell me first which folder I may make projects in.")
    plain = re.sub(r"[^\w\- ]+", "", name).strip().replace(" ", "-")[:60]
    if not plain:
        raise RegistryError("What should the project be called?")
    path = folder / plain
    if path.exists():
        raise RegistryError(f"{path} already exists.")
    path.mkdir()
    (path / "README.md").write_text(f"# {name.strip()}\n", encoding="utf-8")
    git.git(path, "init", "-q", "-b", "main")
    git.git(path, "add", "README.md")
    git.git(path, *git.identity(path), "commit", "-q", "--no-verify", "-m", "Start")
    return register(path, name=name.strip(), store=store)


def _free_name(name: str, store: ProjectStore) -> str:
    taken = {p["name"].lower() for p in store.rows("projects")}
    if name.lower() not in taken:
        return name
    return next(
        f"{name} {n}" for n in range(2, 1000) if f"{name} {n}".lower() not in taken
    )


def refresh(
    project: dict[str, Any], store: ProjectStore | None = None
) -> dict[str, Any]:
    """Look at the files again, for a project whose stack has changed. Commands the
    user set themselves are kept."""
    store = store or default_store()
    found = detect(Path(project["path"]))
    chosen = json.loads(store.meta(f"commands:{project['id']}") or "{}")
    found["commands"] = {**found["commands"], **chosen}
    store.update("projects", project["id"], updated=time.time(), **found)
    return store.get("projects", project["id"]) or project


def set_command(
    project: dict[str, Any],
    kind: str,
    argv: list[str],
    store: ProjectStore | None = None,
) -> None:
    """The user's own test, build, lint or dev command."""
    store = store or default_store()
    if kind not in ("test", "build", "lint", "dev"):
        raise RegistryError("Use test, build, lint or dev.")
    key = f"commands:{project['id']}"
    chosen = json.loads(store.meta(key) or "{}")
    chosen[kind] = argv
    store.meta(key, json.dumps(chosen))
    store.update(
        "projects",
        project["id"],
        commands={**project["commands"], kind: argv},
        updated=time.time(),
    )


def discover(limit: int = 40, store: ProjectStore | None = None) -> list[str]:
    """Project folders in approved places that aren't registered yet."""
    known = {p["path"] for p in (store or default_store()).rows("projects")}
    found: list[str] = []

    def look(folder: Path, depth: int) -> None:
        if len(found) >= limit:
            return
        if any((folder / m).exists() for m in MARKERS):
            if str(folder) not in known:
                found.append(str(folder))
            return  # what is inside belongs to it
        if depth == 0:
            return
        try:
            children = sorted(p for p in folder.iterdir() if p.is_dir())
        except OSError:
            return
        for child in children:
            if not child.name.startswith(".") and not child.is_symlink():
                look(child, depth - 1)

    for folder in policy.folders():
        look(folder.resolve(), 3)
    return found


def projects(store: ProjectStore | None = None) -> list[dict[str, Any]]:
    return (store or default_store()).rows(
        "projects", tail="ORDER BY last_activity DESC"
    )


def find(value: str = "", store: ProjectStore | None = None) -> dict[str, Any]:
    """The project the user means; the one last active when they named none."""
    known = projects(store)
    if not known:
        raise RegistryError(
            "I don't know any projects yet. Tell me which folder your projects are "
            "in and I'll look."
        )
    words = re.sub(r"[^\w]+", " ", value.lower()).strip()
    words = re.sub(r"^(the|my|our)\s+|\s+(project|app|application|repo)$", "", words)
    if not words or words in (
        "latest", "last", "current", "newest", "project", "app", "application", "it",
        "latest project", "current project",
    ):  # fmt: skip
        return known[0]

    def plain(p: dict[str, Any]) -> str:
        return re.sub(r"[^\w]+", " ", p["name"].lower()).strip()

    for test in (
        lambda p: value in (p["id"], p["path"]),
        lambda p: plain(p) == words,
        lambda p: plain(p).replace(" ", "") == words.replace(" ", ""),
        lambda p: words in plain(p) or plain(p) in words.split(),
    ):
        matches = [p for p in known if test(p)]
        if len(matches) == 1:
            return matches[0]
        if matches:
            names = ", ".join(p["name"] for p in matches[:5])
            raise RegistryError(f"Several projects fit “{value}”: {names}. Which one?")
    names = ", ".join(p["name"] for p in known[:8])
    raise RegistryError(f"I don't know a project “{value}”. I know: {names}.")


def forget(project: dict[str, Any], store: ProjectStore | None = None) -> None:
    """Drop the record and everything remembered about it. Its files stay."""
    store = store or default_store()
    for table in (
        "facts", "activity", "alerts", "delegations", "runs", "jobs", "assignments",
    ):  # fmt: skip
        store.delete(table, "project_id=?", (project["id"],))
    store.delete("projects", "id=?", (project["id"],))


# -- memory ------------------------------------------------------------------------


def _clean_fact(kind: str, text: str) -> str:
    from ultron.server.ultron_safety import looks_secret

    if kind not in FACT_KINDS:
        raise RegistryError(f"Use one of: {', '.join(FACT_KINDS)}.")
    text = " ".join(text.split())[:1000]
    if not text:
        raise RegistryError("There is nothing to remember.")
    if looks_secret(text):
        raise RegistryError("That looks like a password or key, so I won't store it.")
    return text


def remember(
    project_id: str,
    kind: str,
    text: str,
    *,
    source: str = "user",
    store: ProjectStore | None = None,
) -> None:
    store = store or default_store()
    text = _clean_fact(kind, text)
    if not store.rows(
        "facts", "project_id=? AND kind=? AND text=?", (project_id, kind, text)
    ):
        now = time.time()
        store.insert(
            "facts",
            project_id=project_id,
            kind=kind,
            text=text,
            source=source,
            created=now,
            updated=now,
        )


def facts(
    project_id: str, text: str = "", store: ProjectStore | None = None
) -> list[dict[str, Any]]:
    """What is remembered, newest first; only what mentions *text* when given."""
    found = (store or default_store()).rows(
        "facts", "project_id=?", (project_id,), "ORDER BY updated DESC, id DESC"
    )
    words = [w for w in re.findall(r"\w+", text.lower()) if len(w) > 2]
    if not words:
        return found
    scored = [(sum(w in f["text"].lower() for w in words), f) for f in found]
    return [f for s, f in sorted(scored, key=lambda x: -x[0]) if s]


def correct(fact_id: int, text: str, store: ProjectStore | None = None) -> bool:
    store = store or default_store()
    fact = store.get("facts", fact_id)
    if fact is None:
        return False
    return store.update(
        "facts",
        fact_id,
        text=_clean_fact(fact["kind"], text),
        source="user",
        updated=time.time(),
    )


def forget_fact(fact_id: int, store: ProjectStore | None = None) -> bool:
    return (store or default_store()).delete("facts", "id=?", (fact_id,)) > 0


def export(project: dict[str, Any], store: ProjectStore | None = None) -> str:
    """Everything stored about a project, as JSON for the user."""
    store = store or default_store()
    where = ("project_id=?", (project["id"],))
    return json.dumps(
        {
            "project": project,
            **{
                t: store.rows(t, *where)
                for t in ("facts", "activity", "delegations", "jobs")
            },
        },
        indent=2,
        ensure_ascii=False,
    )


__all__ = [
    "FACT_KINDS",
    "RegistryError",
    "correct",
    "create",
    "detect",
    "discover",
    "export",
    "facts",
    "find",
    "forget",
    "forget_fact",
    "projects",
    "refresh",
    "register",
    "remember",
    "set_command",
]
