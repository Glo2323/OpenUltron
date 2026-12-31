# Ultron autonomy audit, 31 December 2026

The base is sound: Ultron already has a persistent, verified task runner. Four things in it are broken, and Claude, the terminal, a project registry and proactive alerts are missing.

This was checked on commit `c64875d` in a Linux container, by running it. Anything that needs a real Windows desktop, microphone, phone or AI account is marked "not tested here".

## Baseline

| Check | Result |
|---|---|
| Backend tests | 11,018 passed, 11 failed, 324 skipped |
| Frontend tests | 615 passed, 0 failed |
| Server start, chat reply, status pages | Work with a stand-in local model |
| Project worker start, progress, completion | Works with a stand-in OpenCode |

The 11 failures are in connectors, page loading and the browser tool. They match the number recorded on 29 December, when upstream had the same ones (blocked sites and the missing Rust extension). Many of the skipped tests only run on Windows.

## Broken

| What | Evidence | Effect |
|---|---|---|
| A crashed worker is still reported as running | Killed the worker process; status kept saying RUNNING, "live worker confirmed", and "continue" refused to restart it | False status after a crash. Seen on Linux; Windows not tested here |
| Scrolling in desktop apps | `desktop_scroll` is defined twice since a merge. With Windows calls faked, 3 of its own tests fail | "Scroll left", "scroll over this list" and the check that the window is in front are lost. Some AI services refuse duplicate tool names |
| Changing its own code (`self_dev`) | It reads `AGENTS.md`, which isn't in the repository, and stops with "file not found" | The feature can't plan or build anything |
| "Check what Claude is working on" | Answered with the self-test checklist | Questions with "what" and "check" go to the wrong place |

## Feature by feature

| Area | State | Notes |
|---|---|---|
| Task runner (plans, dependencies, retries, verification) | Works | Tasks complete only when their checks pass. Survives closing the window |
| Stopping a project | Partial | Takes effect only after the running task ends. There is no emergency stop |
| Starting a project by voice or chat | Partial | Only for a plan already created and authorized in the terminal |
| Crash recovery | Partial | Unknown outcomes wait for approval, which is right, but see the crash bug above |
| OpenCode | Partial | Chat calls block up to 3 minutes. "Alive" is Ultron's own process, not OpenCode's |
| Claude | Missing | Claude Code is only used inside `self_dev`, through OmniRoute, never with your own Claude account |
| Files | Partial | Desktop only: create, read. Elsewhere: find, open, move into six folders. No edit, rename, backup or undo |
| Terminal | Missing in chat | A shell tool exists for other agents, but not for the assistant you talk to |
| Desktop apps (click, type, keys, drag) | Works in tests | Uses Windows accessibility first, then sight. Asks before risky clicks. Not tested here on a real desktop |
| Closing, minimising, switching windows | Partial | Closing an app ends its process. No window list, minimise or maximise |
| Browser | Works in tests | Ultron's own browser and the user's Edge or Chrome |
| Project registry and discovery | Missing | |
| Monitoring (commits, tests, processes) | Missing | Nothing watches a project unless you ask |
| Notifications | Partial | Tray, HUD, Telegram and phone all exist, but only for reminders, briefs and phone prompts. Waiting messages are lost on restart |
| Dashboard | Partial | One status line in the HUD. No project page |
| Memory | Partial | Facts and lessons, with inspect and delete. Nothing per project, and no correct or export |
| Scheduling | Duplicated | Three schedulers: reminders, scheduled prompts, recurring agents. They don't conflict, so they stay |
| Permissions | Partial | Risky actions ask first and secrets are hidden from AI models, but the rules are fixed in code. No settings, no single way to revoke a tool family |
| Several agents together | Missing | No ownership, conflict check or separate worktrees outside `self_dev` |

## What gets built

The existing task runner stays the single place that runs and records work. Claude becomes another worker for it. New parts sit beside it: a registry, a monitor, a permission policy, a notifier and a Projects page.

1. Repair the four broken items and add tests for them.
2. Add files, terminal and window control behind one permission policy, with an emergency stop.
3. Add Claude through the Claude Code command line, using your own sign-in.
4. Add the registry, discovery, evidence-based status and project memory.
5. Add monitoring, alerts and the Projects page.
6. Add hand-offs between agents, with separate worktrees and conflict checks.
