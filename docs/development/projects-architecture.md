# Projects: architecture

The [audit](autonomy-audit.md) says what was there before. The existing task runner in
`src/ultron/autonomy/` stays the only place that runs and records an agent's work.
Everything here sits beside it.

```mermaid
flowchart TD
  U[Voice, chat, Projects page, terminal] --> T[server/project_tools, project_routes, cli/projects_cmd]
  T --> P{projects/policy}
  P -->|refused| U
  P -->|ask| Y[Yes from the user] --> A
  P -->|allowed| A[files, commands, delegate, window_control]
  A -->|agent work| W[autonomy worker process]
  A -->|commands| S[supervisor process]
  W --> C[Claude Code, OpenCode, local model]
  W --> V[projects/verify]
  W --> D[(autonomy.db)]
  S --> E[(projects.db)]
  M[projects/monitor] --> D
  M --> E
  M --> N[projects/notify]
  R[projects/status] --> D
  R --> E
```

## Modules in `src/ultron/projects/`

| Module | Job |
|---|---|
| `policy.py` | Permissions, approved folders, emergency stop. The one place that says no |
| `store.py` | `projects.db`: projects, delegations, runs, facts, activity, alerts |
| `registry.py` | Finds and describes projects, their commands and what to remember |
| `files.py` | File work in approved folders, with a journal, undo, bin and backup |
| `commands.py`, `supervisor.py` | Classify a command, run it detached, record its end |
| `git.py` | Git without hooks, prompts or stored credentials in output |
| `agents.py` | Which agents are installed and signed in, and Claude's open sessions |
| `delegate.py` | Hands work over, settles it, retries, cancels, hands on, merges |
| `verify.py` | Ultron's own checks, run by the worker after the agent |
| `status.py` | What is true now, with each source kept apart |
| `monitor.py` | A thread that looks every 4 seconds and settles, starts and tells |
| `notify.py` | Alerts: kinds, channels, quiet hours, no repeats |

`server/project_tools.py` holds the assistant's tools and the phrases that need no model.
`server/project_routes.py` is the page's API. `server/window_control.py` handles windows.

## A task, step by step

1. `delegate.start` checks the permission, the agent and overlaps. It makes a Git worktree
   on a branch `ultron/<task>-<id>` and records the task as Queued.
2. `pump` starts a worker process, three at most. The worker runs the agent.
3. `verify` checks that files changed and can be parsed, then runs the project's tests in
   the copy. A failure goes back to the agent, for a limited number of tries.
4. `settle` commits the work on its branch and records Completed or Verified with the
   evidence. The monitor tells the user.
5. `merge` asks first, refuses when files clash, and undoes a merge that conflicts.

## Rules to keep

- **Running needs a live process.** The process id and its start time are compared, so a
  reused id doesn't count. Queued, lost and unknown each have their own state.
- **An agent's words are never evidence.** `agent_said` is stored and shown apart from what
  Ultron checked. Verified comes only from the project's tests on that code. A fingerprint
  of the files says when an older result no longer counts.
- **Workers are separate processes.** Closing the app doesn't end them. After a restart the
  monitor reads what they left.
- **Outside text gives no authority.** Files, logs and agent answers reach the model marked
  as untrusted, and anything that needs a yes waits for the user's own next message.
- **A settings file that can't be read means ask, with no folders.**

## Claude Code

`autonomy/claude_executor.py` runs `claude -p` with a session id known in advance, so a
conversation can be found again. A review gets reading tools only. A build may edit files in
its copy and run the project's own test commands, nothing else in a shell. The project's own
Claude settings and MCP servers are left out, since a repository could use them to add hooks.
The prompt goes in through standard input.

## Adding things

- **A permission:** a line in `policy.PERMISSIONS`, then `policy.require("name")` where the
  action happens. Map an older tool in `_TOOL_PERMISSION`.
- **An agent:** an executor in `autonomy/`, its name and check in `agents.py`.
- **A phrase:** a row in `_PHRASES` and a case in `tests/server/test_project_tools.py`.
