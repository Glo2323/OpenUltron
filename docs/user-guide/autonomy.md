# Controlled project autonomy

Ultron now has an explicit, project-scoped task worker. It can execute several
pre-authorized development tasks in sequence, verify each task, persist evidence
to SQLite, and continue without another chat turn. It does **not** create its
own scope or start automatically with the server. OpenCode remains the default
executor; plans can opt into a limited native Ultron worker.

## What was already in Ultron

- Incoming chat/voice requests are handled by the server brain. Tool calls run
  inside that conversational turn and the turn ends with a user-facing reply.
- `ask_opencode` invokes `opencode run --format json`, saves one helper session
  ID and mode in `~/.openjarvis/opencode_bridge.json`, and returns one reply.
  The brain can send follow-ups in the same turn, but this is not a durable
  project queue; it waits for another user turn when the turn ends or OpenCode
  needs a decision.
- `TaskScheduler` persists cron/interval/once prompts in `scheduler.db` and
  polls them only while its background thread is running. It executes one
  scheduled prompt at a time; it has no dependency graph, project approval
  manifest, completion verifier, or next-development-task selection. The
  scheduler CLI can also run without an attached `UltronSystem`, in which case
  it records a dry-run.
- Conversation sessions and the configured memory backend preserve chat context
  and recalled facts, not executable project checkpoints.
- The server also has a separate `AgentScheduler` for registered recurring
  agents. That does not turn the OpenCode bridge into a project executor.

Those distinctions are why persistent scheduled-task storage alone did not
make consecutive development work autonomous.

## Components

Implementation lives under `src/ultron/autonomy/`:

- `task_manager.py` validates immutable JSON plans, dependencies, unique keys,
  workspace allow-lists, project authorization, and per-task approvals.
- `task_memory.py` is the SQLite source of truth at
  `~/.openjarvis/autonomy.db` (or the configured `OPENJARVIS_HOME`). Atomic
  reservations prevent the same queued task from being claimed twice. A task
  remains `QUEUED` until the selected worker process is verified alive; only
  then are `RUNNING`, the attempt count, and the execution-call count
  persisted. It stores plans, dependencies, task state, session IDs, outputs,
  verification evidence, observed workspace changes, and audit events.
- `task_executor.py` calls the supported OpenCode CLI in the declared workspace
  and runs verification commands as argument arrays (never through a shell).
  It intentionally does not pass `--auto`; OpenCode permission prompts remain
  in effect.
- `native_executor.py` starts Ultron's own `native_react` agent in a bounded
  Python subprocess. Its default agent tool is `workspace_fs`, whose reads and
  writes are confined to the authorized workspace, reject common credential
  files and internal directories, and make verified backups before overwriting
  files. A task may separately opt into the read-only, exact-host-scoped
  `native_browser_read` tool. Tool operation metadata and the selected backend
  are persisted with task evidence. It does not invoke OpenCode.
- `autonomy_engine.py` claims a dependency-ready task, delegates it, verifies
  it, records the result, and selects the next authorized task.
- `recovery_manager.py` applies bounded backoff only when the plan explicitly
  marks a task `retry_safe`. A timeout or permission request has an unknown or
  approval-dependent outcome and is escalated instead of automatically replayed.
  A safe retry includes the previous verifier failure in the next executor
  prompt so it can attempt a correction.
- `progress_reporter.py` writes evidence-based Markdown reports under
  `~/.openjarvis/autonomy-reports/`. The same persisted snapshot powers the
  read-only `/v1/ultron/autonomy` endpoint, the HUD's project activity line, and
  conversational progress answers. The HUD's `Voice · Standby` describes only
  microphone/voice state; it does not mean a separate project worker is idle.

The CLI is `ultron autonomy`. The feature is opt-in and does not change the
existing chat, voice, scheduler, or OpenCode bridge behavior.

## Authorization and safety

1. A JSON plan imports as a `draft`; import never executes code.
2. `authorize` displays the objective, workspace, model, call cap, and exact
   tasks and requires an interactive confirmation.
3. Tasks marked `requires_approval: true` remain `WAITING_APPROVAL` until
   separately approved.
4. Each task needs at least one verification command. A task is not completed
   unless every verifier returns success.
5. Only `ollama`, `lmstudio`, `llamacpp`, and `vllm` model providers are allowed
   by default. The plan must name `provider/model`; the worker never inherits an
   uninspected OpenCode default model. To allow another provider name, set
   `ULTRON_AUTONOMY_LOCAL_PROVIDERS` to a comma-separated list **only after**
   independently confirming that provider is configured for a local/free
    endpoint. A router name alone cannot prove its upstream is free.
6. `max_execution_calls` is the generic plan field; the legacy
   `max_opencode_calls` name remains accepted. It is persisted in the existing
   SQLite counter and counts retries as executions. Each task and worker run
   also has a timeout/runtime limit. `max_memory_mb` bounds sampled worker and
   verifier process-tree RSS; it does not cap the separate model server or GPU
   memory.
   The OpenCode worker rejects unapproved remote providers and pauses on
   OpenCode-reported non-zero cost. Cost reporting is provider-dependent and
   is not a billing meter.
7. Workspace paths are resolved before use. If
   `ULTRON_AUTONOMY_ALLOWED_ROOTS` is set, plans outside those roots are
   rejected. Neither executor is an OS sandbox: native file operations are
   application-confined, while the worker and verifier processes run as the
   current local account. Do not authorize untrusted plans or weaken OS
   permissions.
8. Deployment, publishing, purchases, financial transactions, unrelated
   deletion, credential exposure, and security-setting changes are not
   authorized by this worker. Put actions needing human judgment in a
   separately gated task.

If a worker exits while a task is `RUNNING`, status checks verify the recorded
worker process identity and will not claim the task is active when that process
is gone. On recovery, Ultron also checks the separately recorded executor PID
and creation time, terminates a still-matching orphaned executor tree, and then
changes the task to `WAITING_APPROVAL`. PID reuse is detected rather than
killing an unrelated process. If process identity cannot be verified or cleanup
is denied, recovery stops instead of allowing overlapping execution. It will
not repeat an operation with an unknown outcome. Review the workspace and
persisted task output before approving it again. Tasks interrupted by an older
version may not have executor identity metadata; inspect for orphaned processes
manually before approval. A queued task is not reported as running merely
because it was reserved.

## Native workspace mode

Set `"agent": "native_react"` in the plan to use Ultron's built-in ReAct loop
instead of the OpenCode CLI. The model must be written as `provider/model` and
use `ollama`, `lmstudio`, `llamacpp`, or `vllm`. Native mode checks that the
configured provider URL uses `localhost`, `127.0.0.1`, or `::1`, and refuses a
non-loopback endpoint. This check cannot prove what a local proxy or model
server does upstream; configure that service deliberately.

For example, copy `examples/autonomy/native_workspace_plan.json`, replace the
workspace with a project directory, review every task and verification argv,
then create, inspect, authorize, and run it:

```powershell
ultron autonomy create .\native-plan.json
ultron autonomy status prj_<id>
ultron autonomy authorize prj_<id>
ultron autonomy worker prj_<id>
```

In this mode, the agent receives `workspace_fs` by default. It cannot run shell
commands or use Ultron's live computer-control tools. File writes use
same-directory atomic replacement and are read-back verified; overwritten or
moved files are copied to
`~/.openjarvis/autonomy-backups/<project-id>/` (or the configured
`OPENJARVIS_HOME`); backup directories/files are owner-only on POSIX and use
inherited Windows ACLs. The `move` operation is disabled unless that individual
task was marked `requires_approval: true` and separately approved. Copy refuses
to overwrite. File reads are limited to 1 MiB; writes and copy/move inputs to
10 MiB. Common credential filenames, `.git`, dependency folders, and paths
outside the workspace are denied.
The native worker also requires at least one successful supplied-tool call;
model narration alone is not treated as execution evidence. Each task's
independent verification commands must still pass before it is marked complete.

### Optional browser reading

Network access is off by default. To allow one task to read a public site, add
an exact DNS hostname list to that task in the reviewed plan:

```json
{
  "key": "research",
  "title": "Read the documentation",
  "prompt": "Read the public installation guide, save the Linux requirements to research-summary.md, and report the file.",
  "browser_hosts": ["docs.example.com"],
  "verification": [
    ["python", "-c", "from pathlib import Path; p=Path('research-summary.md'); assert p.is_file() and p.stat().st_size > 0"]
  ]
}
```

Install the optional browser dependency and Chromium before running such tasks:
`uv sync --extra browser` and `uv run playwright install chromium`.

The authorization review prints each task's browser host allowlist. The browser
tool can only navigate and read text; it cannot click, type, submit forms, or
use the user's authenticated browser profile. It uses a fresh headless
Playwright session in the worker subprocess with JavaScript and service workers
disabled, permits only HTTP(S) GET/HEAD
requests to exact listed hosts, checks the initial URL and every intercepted
request/redirect with Ultron's SSRF policy, and records host/status/title
metadata (not full URLs or query strings). Subresources and redirects to hosts
not listed are blocked. List every needed public asset/API host explicitly.
This is an application-level boundary, not a network sandbox; review hostnames
as carefully as the rest of the task. GET endpoints can still have
server-side effects, so approve only sites and paths you trust. Do not list
local/private hosts. The persisted status report includes each task's host scope.

Important boundaries:

- This is **not** a Windows/Linux/macOS security sandbox. Path checks are
  enforced by Ultron's tool, but the Python worker itself has the local user's
  OS permissions. A hostile local process could also race filesystem changes.
- Verification argv is executed as a separate host subprocess, with no shell
  interpolation and a filtered environment, but the exact commands are
  authorized as part of the reviewed plan. A verifier such as Python or a test
  runner can execute project code and has the same local-account filesystem
  permissions. Review those commands before authorizing.
- The worker and verifier do not inherit API-key environment variables. This
  does not prevent a configured loopback service from forwarding requests or
  incurring costs; Ultron cannot verify upstream billing.
- The memory cap applies to the worker child, not the separately running model
  service. Timeouts terminate the monitored worker process tree. If a worker
  is interrupted after a possible file change, recovery terminates a verified
  orphan when possible and still requires human review; Ultron does not
  automatically replay the task.
- Native mode does not coordinate Windows UI Automation, voice, authenticated
  browser sessions, or other system tools. The existing live desktop tools
  depend on interactive confirmations and are intentionally not exposed to a
  background worker. OpenCode remains available for the existing executor
  workflow and remains the default for plans without `"agent": "native_react"`.

## Create and run a project

Copy `examples/autonomy/five_task_plan.json`, replace its `workspace` with a
dedicated scratch project directory, and choose a model shown by `opencode
models` that uses an allowed local provider. The example uses
`ollama/qwen3.5:9b`; pull it locally with `ollama pull qwen3.5:9b` if needed.
The plan's optional `agent` field defaults to OpenCode's
`build` agent; a custom agent must be configured and reviewed separately.
For the example, copy `examples/autonomy/ultron-task.md` to
`<workspace>/.opencode/agents/ultron-task.md` and
`examples/autonomy/opencode.json` to `<workspace>/opencode.json`. The agent
allows project file tools while denying shell tools and access to external
directories; project authorization is the approval for those edits, and
task-level approval gates still apply. The model config sets an 8K context,
6144 input tokens, 2048 output tokens, and disables Qwen thinking output. If
Ollama is configured for a different context, keep the OpenCode `limit` values
in sync; OpenCode's limits do not themselves configure Ollama's server context.
Review custom agents carefully: Ultron does not override their OpenCode
permissions or pass OpenCode's `--auto` flag.

```powershell
ultron autonomy create .\my-plan.json
ultron autonomy status prj_<id>
ultron autonomy authorize prj_<id>
ultron autonomy worker prj_<id> --max-tasks 10
```

`worker` stays in the foreground and automatically advances through dependency-
ready tasks. It exits when the project completes, an approval is needed, an
unrecoverable failure occurs, or a task/execution/runtime limit is reached.
Start it again to resume after a limit or approval. A project can be stopped with
`Ctrl+C`, `ultron autonomy pause <id>`, or `ultron autonomy stop <id>`.
`pause` is resumable; `stop` is terminal. External pause/stop takes effect at a
task boundary, so an active worker call can continue until its timeout.

```powershell
ultron autonomy approve-task <project-id> <task-id>
ultron autonomy resume <project-id>
ultron autonomy worker <project-id>
ultron autonomy status <project-id>
ultron autonomy list
```

To prevent accidental work outside a chosen directory, set an explicit root
allow-list before importing:

```powershell
$env:ULTRON_AUTONOMY_ALLOWED_ROOTS = 'C:\work\approved'
```

On Windows, start a persistent worker in a separate terminal with the command
above. The worker remains operational only while that process is running. The
current implementation does **not** install a Windows service, scheduled task,
or boot-time autostart. SQLite state survives restarts; after an unexpected
shutdown, a person must restart the worker and review any interrupted task.
There is no scheduled push/report delivery; reports are written locally after
task transitions and on `status`. Project, milestone, dependency, task, and
result status all come from the imported SQLite plan and its audit records;
external roadmap notes are not used to infer execution state.

## Plan format

See `examples/autonomy/five_task_plan.json`. A task has a stable key, milestone,
prompt, dependency keys, priority, timeout, an argv-only verifier, and optional
retry/approval controls. Plan edits require creating a new draft and authorizing
it again; importing the identical plan twice is rejected.

## Verification and limits

Automated tests cover three-task continuation, dependency ordering, approval
gates and plan review, verification failures, bounded retry, duplicate-plan
rejection, interrupted-task recovery, safe pause at task boundaries, process
memory limits, OpenCode CLI flags, workspace path confinement, write backups,
native-worker dispatch, loopback enforcement, filtered verifier environments,
and report evidence. Executor/agent integration uses deterministic fakes; the
memory-limit and verifier tests exercise real local subprocesses. No live
native-model end-to-end run is claimed by this test suite. The example plan
also verifies that its expected test module contains and passes the required
number of tests; a bare `python -m unittest -q` can report success when it
discovers no tests.

The foreground worker provides:

- **Autonomous task execution:** yes, across multiple approved tasks while the
  worker process is running.
- **Persistent operation:** only as a manually started process; no service or
  OS scheduler is installed by this change.
- **Restart recovery:** persisted and tested; interrupted work is
  approval-gated rather than replayed.

Live end-to-end check on 2026-12-21 used local `ollama/qwen3.5:9b` (Q4_K_M),
the limited file-only agent, the example's 8K OpenCode limits, and no `--auto`
flag. Ollama reported a 4K context for the live model process. The final run
completed all five dependent tasks in five calls and passed their verifiers in
one worker invocation. The plan verified four unit tests, the function's
normal and edge behavior, and accurate README content. A separate run exercised
the bounded documentation retry: verification caught invented API details,
the retry corrected the README, and all tasks then passed. Reports are saved
under the configured `autonomy-reports` directory.

An earlier live run with `ollama/qwen3.5:2b` completed only package creation;
verification caught an empty implementation file, and a separate retry probe
produced a broken import. An initial 9B run also showed why verifiers must check
the requested paths and content: it put the README in the package directory and
invented an unsupported function parameter. The stricter plan verifiers caught
those failures on the final run. This demonstrates bounded, verified
multi-task execution on the tested example, not general reliability for
arbitrary projects or self-directed goal creation.

Active-call recovery was exercised in a disposable workspace by interrupting
the worker while `opencode-cli.exe` was running. A fresh worker changed the
persisted `RUNNING` task to `WAITING_APPROVAL`, left the call count unchanged,
and did not replay it; the task's marker file remained absent. A separate
seeded-state restart check also verified recovery without replay. Interruption
is therefore fail-closed, but it intentionally requires a person to review and
approve any retry.
