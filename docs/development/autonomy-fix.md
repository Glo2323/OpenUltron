# Autonomy: causes and repair

On 2026-12-30 Ultron was asked "Find the error and fix it. Once fixed, try to rerun." He
asked for a yes to run `cat .env`, said `cat` isn't installed, asked again for `grep`
after "I authorize any steps", and gave up with "Tell me which window or button to focus
on". This page says why, what changed, and what has been proven.

## Root causes

| Seen | Cause in the code (at 0088a50) |
|---|---|
| A yes for every command | `commands.classify` knew only a project's exact test, build, lint and dev commands and some Git reads. Everything else, `ls` and `npm test` included, was `other_commands`, which `policy` marks "always ask" |
| "I authorize any steps" did nothing | No code understood or stored it. It was one more chat message, and it even dropped the question that was waiting |
| The task ended after each yes | `ultron_brain._approved` ran that one command and returned its result as the whole answer. The model never saw it, and nothing remembered the request |
| `cat` "isn't installed" | `commands.resolve` raised that text straight to the user. Nothing knew the system, its tools or another way |
| "Which window or button" | A fixed sentence for when the 16 rounds are used up, for any kind of task. Requests about code were also framed as work on the screen |
| "Fix" could find nothing | `agent_task fix` ran the build and the tests only. An app that fails when it starts passed both |
| A restart lost everything | The waiting question and the request were in memory only |
| Risk that nobody had seen | A yes to `cat .env` would have sent the file to the online model, with only a pattern filter in between |

## What changed

| Part | File |
|---|---|
| The task: goal, project, authorizing words, what was tried, evidence, state | `projects/assign.py`, table `assignments` in `projects/store.py` |
| What one approval covers | `commands.routine`, `commands.safe_script` |
| Reading, searching, ports and processes on any system; what is installed; replacements; what failed lately | `projects/environment.py` |
| What kind of failure it is | `projects/failures.py` |
| Repairs outside the code: packages, ports, settings, the project's database | `projects/services.py` |
| `.env` files described, their secrets removed from all output | `projects/secrets.py` |
| The chat goes on after a yes, tries another way after a failure, and reports what happened when it can't | `server/ultron_brain.py`, `server/project_tools.py` |
| The monitor moves tasks on | `projects/monitor.py` |
| Page and routes | `ProjectsPage.tsx`, `server/project_routes.py` |
| Claude's other wording for a reached limit | `autonomy/claude_executor.py` |

## Who may do what

The record of a task is made by code from the user's own words. A model, a file, a web
page or an agent's answer can't make or widen one. It belongs to one project and ends
after 12 hours (2 hours when the chat does the work), with the emergency stop, or when
the user stops it.

| Covered by one approval | Always asked for by itself | Never |
|---|---|---|
| Reading, searching, diagnosing | Publish, push, deploy | `sudo`, registry, firewall, disk and account tools |
| The project's own scripts, tests, build and app | Delete, reset or clean | Values from `.env` in chat or to an AI model |
| Packages the project already lists | New packages | |
| Its Docker services | Files outside the project, inline code | |
| Code changes that passed their checks, local commits | Scripts that changed after the approval | |

## How a task runs

`check → diagnose → choose → repair → check again`. Each step is written down as planned,
authorized, executed, failed, diagnosed, recovered, verified or completed, with the run
and its exit code. "It works" is said only after a passed check that ran after the last
change. For an app this means that it answers on its port. The limits are 25 steps, each
repair once, three tries by a coding agent, and 12 waits of 30 minutes for a limit.

## What has been proven

**The failed job itself, on the Windows 11 PC, with the user's exact words** (commit
e6bf623). Ultron worked alone for 31 seconds and asked nothing:

| Second | State | What |
|---|---|---|
| 1.7 | authorized, planned | The user's sentence. Build, then tests, then the app |
| 7.0 | verified | The build passed, code 0 |
| 13.9 | verified | The tests passed, code 0 |
| 16.2 | failed, diagnosed | The database refuses the app's login |
| 17.5 | planned | Give the project's own database a port of its own |
| 24.6 | recovered | Another database used port 5432. The project's own one moved to 15432, in the Docker file and `.env`, and started |
| 31.1 | verified | The app answers over HTTP |
| 31.5 | completed | Saved as a local commit |

Checked apart from Ultron: the app's health page answers 200, its tables exist, the other
databases on the PC run as before, and `.env` isn't in Git. The repair was found by code,
without a coding agent. `scripts/live_check.py` passed 10 of 10 there with the real Claude
Code, including a bug in code that Claude repaired and Ultron checked. The real Gemini
searched the project without asking.

That run also found faults, repaired since: a search could return a password from a
Docker file, a moved database could take a port the project needs, and three errors were
taken for another kind.

| Asked for | Automatic test |
|---|---|
| A. One approval lasts | `test_the_failed_conversation_now_needs_no_yes`, `test_a_broad_yes_covers_the_rest_of_the_task` |
| B. A missing command | `test_reading_and_searching_never_ask_and_work_without_unix_tools`, `test_a_missing_program_is_replaced` |
| C. A file tool that fails | `test_a_file_the_first_way_cannot_read_is_read_another_way` |
| D. Several steps | `test_a_bug_is_found_fixed_and_checked`, `test_another_database_on_the_port_is_found_and_left_alone` |
| E. Going on after a failure | `test_one_yes_goes_on_with_the_request`, `test_a_failed_change_leads_to_another_try` |
| F. An honest end | `test_what_cannot_be_repaired_is_told_whole`, `test_out_of_rounds_it_tells_what_happened`, `test_a_living_process_is_no_proof` |
| G. Limits | `test_an_authorized_task_covers_ordinary_work_only`, `test_no_tool_lets_a_password_out`, `test_a_voice_nobody_checked_authorizes_nothing` |
| H. A restart | `test_an_assignment_survives_a_restart_at_any_moment` |

Built and tested with stand-ins only: waiting for Claude's limit, starting Docker itself,
running a migration script, moving an app to another port, and OpenCode or a local model
as the second choice.

## What is still limited

- Ultron repairs databases only when the project's own Docker file describes them. For
  another one he says what is wrong and what he needs.
- He knows the failures listed in `failures.py`. Anything else goes to a coding agent with
  the output.
- One approval doesn't cover several projects at once.
- A program that watches its files, such as `node --watch`, may restart when Windows notes
  that a file was read. If two copies run, the other one can take the port.
- An app that opens no port can only be seen to stay alive, and he says so.
- The model can still choose badly in a free chat. The limits, the second try and the
  report are code, but how good its plan is depends on the model.
