# Controlled OpenCode autonomy

Ultron now has an explicit, project-scoped task worker. It can execute several
pre-authorized development tasks in sequence, verify each task, persist evidence
to SQLite, and continue without another chat turn. It does **not** create its
own scope, accept OpenCode permissions, or start automatically with the server.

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
  remains `QUEUED` until the executor verifies that its OpenCode process is
  alive; only then are `RUNNING`, the attempt count, and the OpenCode call count
  persisted. It stores plans, dependencies, task state, session IDs, outputs,
  verification evidence, observed workspace changes, and audit events.
- `task_executor.py` calls the supported OpenCode CLI in the declared workspace
  and runs verification commands as argument arrays (never through a shell).
  It intentionally does not pass `--auto`; OpenCode permission prompts remain
  in effect.
- `autonomy_engine.py` claims a dependency-ready task, delegates it, verifies
  it, records the result, and selects the next authorized task.
- `recovery_manager.py` applies bounded backoff only when the plan explicitly
  marks a task `retry_safe`. A timeout or permission request has an unknown or
  approval-dependent outcome and is escalated instead of automatically replayed.
  A safe retry includes the previous verifier failure in the resumed OpenCode
  session so it can attempt a correction.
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
 6. `max_opencode_calls` is persisted and counts retries as calls. Each task and
    each worker run also has a timeout/runtime limit. `max_memory_mb` bounds
    sampled OpenCode process-tree RSS and terminates that tree if exceeded; it
    does not cap the separate Ollama/model server or GPU memory. Default financial
   authorization is $0: remote/paid providers are rejected. OpenCode-reported
   nonzero cost pauses the project. Cost reporting is provider-dependent, so
   configure a genuinely local/free model; this is not a billing meter.
7. Workspace paths are resolved before use. If
   `ULTRON_AUTONOMY_ALLOWED_ROOTS` is set, plans outside those roots are
   rejected. OpenCode runs with the workspace as its current directory, but
   **this is not an OS filesystem sandbox**: OpenCode/tool permissions and local
   account access still matter. Do not authorize untrusted plans or weaken
   OpenCode permissions.
8. Deployment, publishing, purchases, financial transactions, unrelated
   deletion, credential exposure, and security-setting changes are not
   authorized by this worker. Put actions needing human judgment in a
   separately gated task.

If a worker exits while a task is `RUNNING`, status checks verify the recorded
worker process identity and will not claim the task is active when that process
is gone. The next worker start changes that task to `WAITING_APPROVAL`. It will
not repeat an operation with an unknown outcome. Review the workspace and
OpenCode session before approving it again. A queued task is not reported as
running merely because it was reserved.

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
unrecoverable failure occurs, or a task/call/runtime limit is reached. Start it
again to resume after a limit or approval. A project can be stopped with
`Ctrl+C`, `ultron autonomy pause <id>`, or `ultron autonomy stop <id>`.
`pause` is resumable; `stop` is terminal. External pause/stop takes effect at a
task boundary, so an active OpenCode call can continue until its timeout.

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
memory limits, OpenCode CLI flags, and report evidence. Most use a fake
OpenCode executor; the memory-limit and verifier tests exercise real local
subprocesses. The example plan also verifies that its expected test module
contains and passes the required number of tests; a bare `python -m unittest -q`
can report success when it discovers no tests.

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
