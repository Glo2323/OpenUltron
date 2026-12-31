# Projects: verified report

What was built for the autonomy and computer control upgrade, how each part was tested, and
what remains untested. State of 2026-12-31. See the [guide](../user-guide/projects.md) for
use and setup, and the [architecture](projects-architecture.md) for how it works.

**Proven on a real Windows 11 PC:** the real Claude Code found a bug in a small sample
project, repaired it, and Ultron tested and merged the repair. Ultron also controlled a real
Notepad window. **Not proven yet:** the microphone, alerts that leave the PC, and OpenCode
or a local model through the new path.

## Test results

| Check | Result |
|---|---|
| Windows 11: `scripts/live_check.py` with the real Claude Code 2.1.358 | 7 of 7 steps passed |
| Windows 11: the same script's window step | Passed |
| Windows 11: tests for projects, agents and tasks | 241 passed, 3 skipped, 0 failed |
| Linux: all backend tests, last full run. Later fixes were tested with the affected tests | 11,167 passed, 324 skipped, 12 failed |
| Of those 12 | 11 failed before this work too: blocked websites and a missing Rust extension. The other was a fault in a new test. Its cause was reproduced and fixed, and it passes since |
| Page tests | 621 passed, type check clean, build works |
| Real Claude Code, not signed in | Ultron stopped there and said so |

The four end-to-end tests from the request are in `tests/projects/test_end_to_end.py`:
building a small app from nothing, a Claude review, watching a program to its end, and a
crash that must not look like success. All four pass, with the stand-in Claude.

## Faults the real runs found

These passed the unit tests and turned up only in a running app. All are fixed and have
tests, except the wording fixes.

- “Release the emergency stop” got no answer, because Ultron took its own words for an echo.
- In a project without a `.gitignore`, Python's cache files counted as an agent's work and
  blocked the merge.
- On Windows no task for an agent ever started. Python in a virtual environment runs behind
  a launcher, so Ultron's worker took itself for a second one. This was there before.
- Stopping a program could fail when it ended at the same moment.
- A Claude Code that crashes on start was called ready.
- A passed test run read its whole log aloud, and a missing file opener gave a raw error.

## Feature by feature

### Status, scrolling and self-development repairs

- **What it does:** Repairs false “running” states, desktop scroll, a misrouted question and retries
  that never told the agent why it failed.
- **Files:** `autonomy/`, `server/ultron_brain.py`, `desktop_control`
- **Tested by:** Regression tests for each.
- **Result:** Passed.
- **Limits:** Real desktop scroll on Windows is untested.

### Files

- **What it does:** Create, read, edit, move, copy, rename, search, delete, back up and undo
  in approved folders.
- **Files:** `projects/files.py`
- **Tested by:** `test_files.py`, incl. links leading out, secrets, undo.
- **Result:** Passed.
- **Limits:** None found.

### Commands

- **What it does:** Runs without a shell, in a separate process, with logs, time limit and
  stop.
- **Files:** `projects/commands.py`, `supervisor.py`
- **Tested by:** `test_commands.py`, and tests run from the page in a browser.
- **Result:** Passed.
- **Limits:** A project's test script can change after you added it, and it runs with your
  rights.

### Windows of apps

- **What it does:** List, switch, minimize, maximize, restore, close; close never forces.
- **Files:** `server/window_control.py`
- **Tested by:** Tests against a stand-in for Windows.
- **Result:** Passed, also on real Windows 11.
- **Limits:** Tried with Notepad only.

### Clicks, typing, keys

- **What it does:** Existing feature, now behind a permission and the emergency stop.
- **Files:** `server/ultron_brain.py`, `projects/policy.py`
- **Tested by:** Existing tests plus permission tests.
- **Result:** Passed.
- **Limits:** Not tried on a real desktop here.

### Claude: tasks and reviews

- **What it does:** Uses your own Claude Code. Results, sessions and denials are recorded.
- **Files:** `autonomy/claude_executor.py`, `projects/agents.py`, `delegate.py`
- **Tested by:** `test_delegate.py`, end-to-end tests and a browser run, with a stand-in
  Claude that speaks the same format.
- **Result:** Passed, also with the real Claude Code on Windows 11.
- **Limits:** The real run was one review and one repair of a tiny project.

### OpenCode and local model

- **What it does:** Same path as Claude, using the existing executors.
- **Files:** `autonomy/task_executor.py`, `native_executor.py`
- **Tested by:** Existing executor tests.
- **Result:** Passed with stand-ins.
- **Limits:** No real OpenCode or Ollama model through the new path.

### Project registry

- **What it does:** Finds projects, their language, commands and Git facts; new projects.
- **Files:** `projects/registry.py`
- **Tested by:** Tests on real folders and Git repositories, and in the browser.
- **Result:** Passed.
- **Limits:** Only looks in approved folders.

### Persistent tasks and crash recovery

- **What it does:** Work goes on when the app closes. Lost work becomes Unknown.
- **Files:** `autonomy/`, `projects/monitor.py`, `store.py`
- **Tested by:** Killed the real server while a task ran: it finished and was settled after
  the restart. Killed the worker in tests.
- **Result:** Passed.
- **Limits:** A PC shutdown ends the work; it isn't restarted by itself.

### Monitoring and alerts

- **What it does:** Finished, failed, blocked and lost work, builds, commits, crashes.
- **Files:** `projects/monitor.py`, `notify.py`
- **Tested by:** `test_monitor.py`; the PC's alert queue read from a running server.
- **Result:** Passed.
- **Limits:** No real Telegram, phone or email alert was delivered.

### Memory for each project

- **What it does:** Facts and preferences: see, correct, delete, export. Things that look
  like secrets are refused.
- **Files:** `projects/registry.py`, `store.py`
- **Tested by:** Tool and route tests.
- **Result:** Passed.
- **Limits:** Spotting secrets is a guess by pattern.

### Agents together

- **What it does:** Up to three at once, own copy and branch each, hand-over, overlap
  warning, merge.
- **Files:** `projects/delegate.py`
- **Tested by:** `test_delegate.py` with real Git, and a merge done from the browser.
- **Result:** Passed.
- **Limits:** `node_modules` and virtual environments are shared with the original, not copied.

### Projects page

- **What it does:** States, evidence, findings, runs, permissions, alerts, stop.
- **Files:** `frontend/src/pages/ProjectsPage.tsx`, `lib/projects.ts`
- **Tested by:** `ProjectsPage.test.tsx` and a scripted browser run.
- **Result:** Passed.
- **Limits:** Not in the phone app.

### Voice and chat commands

- **What it does:** The example sentences become actions without a model.
- **Files:** `server/project_tools.py`
- **Tested by:** Phrase tests and the real chat route.
- **Result:** Passed as text.
- **Limits:** No microphone test.

### Permissions and emergency stop

- **What it does:** One switch for each kind of action; stop survives a restart.
- **Files:** `projects/policy.py`, `server/project_routes.py`
- **Tested by:** `test_policy.py`, and stop, refusal and release through the real chat route.
- **Result:** Passed.
- **Limits:** Protects against mistakes and misled agents, not against programs that already
  run as you.

## Known limitations

- API keys in `cloud-keys.env` are plain text, as before this work. Ultron's new parts don't
  store any password or key.
- An agent's copy starts from the last commit, so it doesn't see uncommitted changes.
- For Claude sessions you opened yourself, Ultron can only say that they are open.
- On the Windows PC a project's status takes about 2 seconds, 5 the first time. Most of it
  is asking Claude Code for its open sessions.
- Verified is only as good as the project's own tests.
- An agent's build and test run have your user rights. They aren't in a sandbox.

## Worth doing next

1. Move the API keys into Windows Credential Manager.
2. Bring the Projects page to the phone.
3. Run agents' tests in a sandbox or container.
4. Run the live check regularly on a Windows machine.
