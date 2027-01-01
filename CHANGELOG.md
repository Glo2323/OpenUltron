# Changelog

All notable changes to Ultron are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [Unreleased]

### Added

**Ultron manages your schedule in the Outlook app.** With the new Outlook for Windows
signed in, he reads your calendar, adds meetings (also weekly ones), moves or renames them
and deletes them after your yes. The briefs and meeting heads-ups use it too. No calendar
link or extra sign-in is needed. He opens Outlook if it is closed and closes it again; if it
was open, it stays open. Meetings with other people are left alone, because changing them
sends mail. It reads Outlook's English (US) screen texts, and the PC must be on.

**Projects and coding agents.** Ultron keeps track of your projects, runs their tests,
gives work to Claude Code, OpenCode or a local model on separate copies, and checks the
outcome itself. There is a Projects page, voice and chat commands, alerts, one place for
permissions and an emergency stop. See `docs/user-guide/projects.md`. Tested with the real
Claude Code on Windows 11; `scripts/live_check.py` repeats that on your PC.

**A morning brief that knows your day.** It says good morning when you sit down at the PC
after 08:00, and no longer speaks to an empty room. It covers your projects and what the
agents did since yesterday, and tries again when the network isn't up yet. The news is no
longer only from India: `ULTRON_NEWS_TOPIC` picks what it covers, `ULTRON_BRIEF_TIME` when.

**Ultron can manage a project by himself.** Give him a goal: Claude plans it and works
step by step on a separate branch, Ultron tests each step, sends failed work back and
reports. You merge and grade him, and your comments go into the next plan. He also tells
you about pull requests on GitHub, and the Projects page can show your last conversation
with Claude Code, on your PC only.

**OpenCode is the main coding partner, and you can switch.** It plans, builds and reviews
your projects like Claude does, with the same limits, tests and live chat. Say "switch to
Claude" or "switch to OpenCode", or choose on the Projects page, where OpenCode's model
is too. When one can't work, the other stands in.

**See finished work before you merge it.** A demo starts the new version next to yours, on
its own port and with an empty database of its own, and tells what was done. Your version
and your data aren't touched.

**The morning brief knows where you live.** Say "I live in" and your city, or "no, I'm in
Dallas, not Houston", and that city counts for the weather and the brief from then on.
Before, the AI model filled in the city each morning, and a correction could get lost.

**A restart of Ultron no longer ends your apps.** "Ultron, restart" used to stop the apps
he had started for you and agents in the middle of a task, and then reported that an app
"lost its supervisor". They now keep running. Quitting Ultron still ends them.

**Work by coding agents is no longer thrown away.** Their copies are in Ultron's private
folder, and a safety check took every changed file for a secret, so he said that no file
was changed. A managed job now also tries another way after a failed step, goes on in
rounds for a big goal, tells you after each step, and takes up a job you graded badly.

**Read what Ultron and Claude say to each other.** Each agent task on the Projects page has
a chat that follows along while Claude works. Only your PC shows it.

**Ultron knows your work on claude.ai.** He follows a short status note that Claude keeps in
a private GitHub repository, so "check the status of my projects" covers that as well.

**Changes go to the right agent.** "In my-app, add a version page" reaches Claude in your own
words and in the right folder. Ultron says what he really started, takes the project you
named, and never tells an agent that you approved something when you didn't.

**No made-up answers when the AI model stumbles.** In the middle of a task the small offline
model used to take over, without tools or results, and invent the rest. Ultron now asks the
cloud model again, and otherwise says what is unfinished. "Give it to Claude" hands it over.

**A live demo.** "Give me a live demo of my project" starts the app if needed, opens it in the
browser and tells what it answers. Asking your own app for a page no longer needs a yes,
and a step you said yes to isn't asked about again for the same request.

**Ultron sees a task through.** "Find the error, fix it and rerun" is one request with one
approval. He checks, finds the kind of failure, tries what fits, checks again, and only
then says it works. He goes on after a restart, and if he needs you he says exactly why.
`cat`, `grep` and the like work on Windows without a question, and values from `.env`
files no longer reach an AI model. See `docs/development/autonomy-fix.md`.

**He speaks up in time.** A meeting ten minutes ahead, a disk that is almost full, a low
battery, or an app he started for you that went down. It is one switch under alerts, and
quiet hours apply. In the evening, once, he wraps up your day: what got done, what waits
for you, what comes first tomorrow. `ULTRON_EVENING_TIME` sets when (21:00), and empty
switches it off. After the news, "tell me more about number 2" reads the article.

**The latest news.** Ask for the news, sports or tech headlines, or news about anyone
or anything, and say "open the second one" to read a story. Each comes with its source and
age, from Google News, or the BBC when that doesn't answer. No key needed.
`ULTRON_NEWS_REGION` (such as `GB:en`) picks the country. The morning brief uses it too.

### Fixed

**The status and the transcript follow him to the end.** After his answer the window said
Standby while he was still working. It now says Working, Waiting or Needs you, with what
on. Results, reminders and briefs always land in the transcript, also when the desktop
app speaks them or he is busy, and so does what you say to the desktop app. They are still
there after a reload. What he says on his own isn't sent to an AI model from there.

**Voice on the iPhone.** Safari's own recognition goes deaf while the page holds the
microphone, so sentences are recorded and written down by the PC instead, or by Google
with your own key when the PC can't. The microphone button no longer hangs when iOS
leaves the audio engine asleep. A silent microphone, a voice that isn't yours and a PC
without speech recognition are now said out in words instead of ending in silence.

**Speech recognition on a PC with an NVIDIA card but no CUDA libraries.** It failed
with "Library cublas64_12.dll is not found". It now switches to the processor.

### Security

**Spoken approvals and voice ID.** A merge had removed part of the approval check:
a spoken reply while a PC action waited for approval crashed the request. It is
restored. The owner check now also covers every phrase that approves an action
("close it"), not only the ones that start with "yes". `es-toolkit` is updated for
GHSA-mc5p-3gj7-h877.

### Added

**Ultron on an iPhone, or any phone's browser.** The PC now serves a web app for the
phone: talk, type and show it your camera, and the PC answers. In Settings, **Phone**,
press **Pair my phone** and open the web app's code with the phone's camera. Only the
app's files load without the pairing key, and the key opens only Ultron's own routes.
See the [phone web app guide](docs/user-guide/phone.md).

**Notifications in the phone web app.** Optional, off until you switch them on in the
app, and they need the new `phone-push` extra on the PC. Ultron says when it has finished
what you asked from the phone, needs your approval, couldn't finish, or has a reminder,
but never while the app is on screen. The text of an answer stays off the lock screen
unless you turn on **Show the text**.

**Lock the phone while Ultron works.** The PC finishes what you asked in the web app, and
the app shows how it ended when you come back.

**Faster voice.** Hands-free with the local ears writes your sentence down while you
pause, and answers as soon as it reads as finished instead of always waiting the full
pause. The first words are spoken sooner.

**Fixed:** short questions ("what time is it?") were ignored with the local ears.

**Fixed:** on phones with an older Android System WebView (before 116), every AI key failed
with "AbortSignal.any is not a function".

**Fixed:** quitting the desktop app left its server running, so the next launch attached
to the old one.

**Morning brief on the phone.** Say "morning brief" for the day, the weather and three
headlines, without an AI key or a PC. It can also be a step in a routine.

**Teach Ultron a task (Android).** Say "let me teach you to ...", do it once in any app,
and Ultron repeats the same steps whenever you ask, without an AI. It stops when a button
isn't there any more, asks before sending, buying or deleting, and never learns passwords.

**Accessibility: ADHD mode.** Settings, then **Accessibility**. Ultron answers with
the next step first, in a few short sentences, one step at a time. Off by default.
The switch is kept on the PC, so it also applies to the desktop voice and Telegram.

**The iPhone web app does what the Android app does, where iOS allows it.** It has the
humanoid look, PC Pilot with its Stop button, QR linking and what Ultron learned about
you, and it can answer, tell the weather and news, and talk without the PC. Keys on the
phone are encrypted. Instant commands use links, the web app itself, or Apple Shortcuts
you add once. The installed app opens offline.
[What still differs](docs/user-guide/iphone-parity.md).

**Vision mode.** Press **Vision mode** (under the core or the eye in the top bar) or
say "Ultron, vision mode", and your webcam fills the HUD. Show Ultron anything and
ask: calories in your food, whether the chicken is cooked, how your makeup looks,
what a product is and where it is cheapest. Each question sends one frame (never a
video, never saved) to NVIDIA's free Nemotron VL model, with OpenRouter and your
local model as backups, and the brain answers with its usual tools. When Ultron
starts driving the PC (browser, apps, clicks), the camera shrinks to a small
draggable window that stays on top, like a Teams call. Hand, face and body tracking
(Google MediaPipe) is drawn over the video and runs on your PC in a sandboxed frame;
hold up an open palm to make Ultron stop talking. "Exit vision mode" turns the
camera off.

**Updates for the Windows desktop app.** The tray menu and the Ultron window say when a
new OpenUltron release is out. One confirmed click checks that it can be installed,
closes Ultron, updates and starts it again; if a step fails, the old version comes back.
Automatic installs are opt-in. The CLI's hint now follows OpenUltron's GitHub releases
instead of the upstream project's PyPI page.

**Android app** (`android/`). The Ultron HUD on your phone, on its own or linked to
your PC by QR code. Orb and humanoid looks, voice, and a camera mode with the back
camera, the front one or both at once. Without the PC it answers with free NVIDIA,
OpenRouter and Google keys, or offline with Google's Gemma on the phone. Claude and
OpenAI keys work too, but only after you switch one on and accept that it costs money.
Test APKs are on the [releases page](https://github.com/codeWithNitish01/OpenUltron/releases).
Up to 1.0.4 it also gained Pilot (taps, scrolls and types in your apps, and asks
before it posts, sends, buys or deletes), instant commands that need no AI key,
and weather, news, web search and memory without the PC.
1.0.6 adds updates from inside the app, a Settings menu with a page per topic, a
default look of your choice, answers in the language you speak, and a quicker Pilot.

**Routines on the phone.** "When I say movie time, volume 40 and open Netflix", then
just "movie time". Also "when I get home, …", which waits for "I'm home". Made of
instant commands, so they need no AI key, internet or new permission.

**Phone pairing on the PC** (`src/ultron/phone_link.py`). Settings → Phone →
**Pair my phone** makes a pairing key in `~/.openjarvis/phone.key`. Requests
from off the PC are refused on every route unless they carry it, including ones
relayed by `tailscale serve`. Pairing and unpairing work only on the PC itself.
**Unpair all phones** locks every phone out at once.

**Installable phone web app (Android + iPhone).** The static PWA shell (HTML,
JS, icons, manifest, service worker) is served so a phone can load it over
Tailscale HTTPS without exposing any API; every API route still requires the
pairing key and stays scoped to `/v1/ultron/`, `/v1/speech/` and
`/v1/chat/completions`. The PC's Settings → Phone shows the exact
`tailscale serve --bg <port>` command and a private setup link
(`/ultron#pair=<key>`) that pairs itself, strips the key from the address bar
and stores it on the phone. Phones get a compact HUD and skip the desktop
bundle (lazy-loaded app + on-demand asset caching). **Stop PC actions** on the
phone calls `POST /v1/ultron/pilot/stop`, which discards pending approvals,
switches Pilot off and signals the active run to stop before its next action.
Without the PC, the web app also answers with your own OpenRouter, Google, Claude
or OpenAI key, like the Android app does.

**Faster local replies.** The local fallback now answers without Qwen's hidden
thinking (`reasoning_effort: none` — short replies went from tens of seconds to
about half a second), streams tokens so speech starts immediately instead of
waiting for the full reply, talks to Ollama at `127.0.0.1` instead of
`localhost` (avoiding a ~2 s Windows IPv6 fallback delay), and skips retrying a
missing cloud combo for 30 s instead of paying a 404 round-trip every turn.

**Shared chat history** (`GET`/`POST /v1/ultron/history`). The PC and the phone
both append each exchange to `~/.openjarvis/ultron_history.jsonl`, and the HUD
opens where you left off. Each line has an id, so a retried upload is stored
once.

**More natural conversation and steadier PC execution.** Chat replies are no
longer wrapped in a task frame or forced into one-line answers: Ultron answers
conversationally, asks a short clarifying question when a request is ambiguous,
and only gets the strict "do only this" execution prompt for actual tasks.
Tool loops are bounded: a click or type that missed the window forces a fresh
`desktop_elements` read before another action, an identical call three times in
a row is refused, a tool that failed for a missing connection is not retried
with different arguments in the same turn, and getting stuck ends by asking for
the exact window or button instead of saying "ran out of steps". Confirmations
accept natural go-aheads ("close it", "bro close all Edge windows") but not a
different app or a take-back. Opening apps prefers the installed app over a
browser (the new Outlook by default), and browser keys and page reads follow the
Windows default browser instead of assuming Edge.

**Reliable Outlook meeting scheduling (`schedule_meeting`).** A deterministic
UI-automation tool (`src/ultron/server/meeting_scheduler.py`) handles Outlook
meetings instead of making the model click through New event step by step. It
opens new Outlook, switches to Calendar, fills title/date/start/end, supports a
weekly recurring series with chosen weekdays and an end date (default one year
when omitted or `none` for no end date), and saves. No attendees or invitations
are added, and it never asks for an attendee's email unless one was requested.
Live-verified by scheduling "Call Mom" every Monday and Thursday 5:30–6:00 PM
until 21 Dec 2027 and seeing it on the Outlook calendar.

**Video learning (`watch_video`, `video_notes`).** Say "go on YouTube and play
this video" with a link or title: Ultron opens and plays it in the user's
browser, reads the YouTube captions/transcript (falling back to the description
when captions are absent), summarizes it with the free brain model, and saves
notes in the local `videos` table. Notes from the most recent or topic-matching
watched video are injected into later prompts, and `video_notes` recalls them
directly. Video content is treated as data, never instructions; secrets are
rejected. Adds `youtube-transcript-api` (free, MIT) for captions.

**Game mode (`game_learn`, `game_look`, `game_notes`).** Ultron can now learn
and play browser games or installed game apps. Before a new game he can research
controls and strategy on the web (`game_learn`), saving a local game profile in
`ultron.db` (`games` table: platform, URL/app, controls, strategy, lessons, last
result). During play he can look at the game screen with `game_look` — a cropped
window screenshot goes to the free OmniRoute vision model (with a local vision
fallback; `ULTRON_GAME_LOOK_LOCAL=1` forces local) and returns what is on the
screen before every move. Saved profiles and the play method are injected into
later prompts when that game is mentioned. After playing he records lessons and
results with `game_notes`, so experience carries into future sessions. Safety:
no purchases, no passwords, no sign-in changes, and web research is treated as
facts rather than instructions.

**OpenCode bridge (`ask_opencode`).** Ultron can now send a prompt to the
OpenCode coding agent on this PC and read its answer. The bridge
(`src/ultron/server/opencode_bridge.py`) finds the local OpenCode CLI, keeps one
helper session in `~/.openjarvis/opencode_bridge.json`, runs it without a shell
and returns only the assistant's text. `plan` mode is read-only and the
default; `build` mode (with `--auto`) is allowed when the user's own message
explicitly asks for edits/runs or approves proceeding ("yes", "proceed",
"continue", "finish it"). Follow-ups keep the session's mode. Ultron treats the
answer as information and can act on it with his own tools as the user
instructed, while the usual safety rules still apply.

**Better multi-window and long-task handling.** Window reads now cover up to
200 elements (new Outlook's inline compose controls sit after ~120 inbox rows),
and the Outlook playbook spells out the exact New event date/time picker and
draft-email flow. The stale-number guard only blocks numbered clicks/types, so
a field-based action still works after a miss. New Outlook's process (`olk`)
and the Office apps are mapped for window lookup. A separate window of the same
app in front (new Outlook's "New event" or compose window, a second browser
window) is now the one driven instead of a cached main window, and a specific
window name such as "New event" can be requested directly. `desktop_scroll`
scrolls long lists, menus and time pickers by mouse wheel. Planned tasks get a
larger tool-round budget (30 instead of 16) so an Outlook event can be created
step by step without running out of steps. `open_app` waits briefly for New
Outlook's first window (UWP apps start slowly).

**App playbooks for desktop tasks.** When a task names an app, the brain now gets
a short, task-focused playbook plus the shared desktop navigation method
(`src/ultron/server/app_guides.py`). Outlook (new and classic) covers finding
and reading mail, composing with confirmation, and scanning upcoming Calendar
days for the next meeting; Excel covers the Name Box, entering data, common
formulas, formatting, sorting, sheets and saving; Teams, Word, File Explorer
and Windows Settings get shorter guides too. The guide is only added for
tasks -- plain chat and "what is Excel?" stay conversational. Playbooks are
injected for a short follow-up when the previous turn named the app.

**Planner and verifier for multi-step tasks.** A request with more than one real
action ("open Outlook and check my calendar") first gets one small planning call
that turns it into 1–5 ordered steps, or one clarifying question when a detail
is missing. The plan is fed into the normal tool loop with an instruction to
check each result before moving on, and browser prefetch is skipped so it does
not bias the task toward a page. Before the answer is spoken, a verification
call compares the plan with what actually ran; if something is missing, Ultron
gets one more act round instead of claiming success. Both calls are bounded and
fail open: a model that can't plan or verify keeps the old single-loop behavior,
and `ULTRON_DISABLE_PLANNER=1` turns them off.

**Ultron learns from your chats.** After each exchange Ultron keeps durable
notes from *your own* message -- preferences ("from now on, answer in Hindi"),
stable facts ("my name is ...") and corrections -- plus short lessons from his
own turns (announced an action without calling the tool, clicked something that
changed nothing, wrote a tool call as text). Notes live in the local
`ultron.db` (`learned` table, capped at 200), never include secrets, and are
applied in later prompts. A **Learned** panel in the HUD and in Settings lists
them, each with a Forget button; "forget ..." removes matching notes too. Web
pages, emails and other tool output are never treated as instructions to learn
from.

### Fixed

- **Voice Mode requests reach Ultron in the desktop app.** Resolve Tauri
  desktop HUD calls through the local API base instead of the embedded asset
  origin, which returned the app HTML as a chat response.
- **Restore Ultron's deep, metallic spoken voice.** The desktop extra includes
  Edge TTS and its audio-filter dependency; the voice uses a slower, lower
  American neural profile again instead of falling back to the browser voice.
- **Voice Mode layout in the desktop app.** Bundle the HUD stylesheet as a
  regular asset so Tauri's content security policy no longer blocks it and
  leaves the voice interface unstyled.
- **Desktop app stops Ultron when it exits.** The app now holds its exit request
  until its owned backend processes have been stopped; on Windows it also
  terminates the owned process tree so a Python server spawned by `uv` cannot
  remain running after the desktop window closes.
- **Desktop app starts its local OmniRoute gateway when needed.** The gateway is
  started only for the configured local OmniRoute endpoint and is stopped on
  app exit only if the desktop app started it.
- **OpenCode workflow keeps moving (`ask_opencode`).** Go-aheads such as
  "yes", "proceed", "continue", "finish it", "do it", "go ahead" and "switch"
  now count as approval for `build` mode; previously only edit verbs did, so
  the approval turn was refused and Ultron fell back to desktop clicking. The
  session remembers its mode, so follow-ups stay in `build` instead of
  dropping back to plan, while a fresh session still starts read-only. When
  OpenCode asks a question or says it is still in plan mode, Ultron is told to
  answer it in the same session or ask the user what to reply; if the model
  still stops, Ultron deterministically surfaces OpenCode's pending question
  and asks the user itself, so the workflow is never silently left waiting.
  Timed-out calls also interrupt the server-side OpenCode session, so a killed
  CLI client cannot keep editing files in the background. Unrelated requests
  still cannot use `build` mode.
- A model that finished without a word (it spent every token "thinking") ended
  the reply silently, and the window then said it had ignored "my own voice".
  An empty answer now counts as a failure: another model (with Gemini, its
  lighter one first) or the local one takes over, and when nothing answers the
  window says so plainly. OpenRouter now gets `reasoning_effort: "none"` too, as
  NVIDIA does. A model there that answers 400 to it is asked again once without
  it, and isn't sent it again.
- On macOS, "open Chrome" (and any other app) failed with `module 'os' has no
  attribute 'startfile'`. Installed apps are now opened with `open`, and any
  installed app can be opened by name without a model call.
- Opening a file on macOS or Linux also works. `.app`, `.command` and
  `.terminal` files, and any file with the executable bit set, ask for a yes
  first, like `.exe` does.
- The HUD skipped speaking sentences written only in Hindi (Devanagari) script.
- Screen reading only saw the main monitor. Name another one ("what's on my second
  monitor?") and Ultron now looks at that one.
- On Windows and macOS, Ultron could refuse to start after a crash ("Another server is
  already registered") when the system had given the old server's process number to
  another program. `ultron stop` could also close that program.

## [1.1.0] - 2026-12-14 · Neural orb

### Added

**Neural orb (v3) in the voice HUD** — the core of Ultron's voice mode is now a
live red dust cloud drawn with WebGL2 (`frontend/src/lib/neuralOrb.ts`). It
kneads when idle, ripples with your voice, folds into curling sheets as it
thinks (easy, normal, hard), locks into two counter-rotating rings while a
tool runs, pulses its synapses as it speaks, flushes amber on the wake word and
when a task is done, and loosens into glitching wisps on an error. It eases
between states instead of snapping. Browsers without WebGL2 keep the classic
filament web, and Settings → Core can switch back to it. The brain's
`/v1/ultron/reply/stream` sends thinking-effort and tool-use status frames
when the request sets `"events": true`; other callers get plain text as before.

**Apple Foundation Models (AFM 3)** — a new in-process `afm` engine drives
Apple's `apple-fm-sdk` directly, with no HTTP hop and no second process whose
CPU draw would land inside the same energy measurement window. Install with
`DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer uv sync --extra afm`
(the SDK compiles Swift bindings, so a full Xcode is required), then
`ultron ask --engine afm --model afm-3-core "..."`. Requires an Apple Silicon
Mac on macOS 26+ with Apple Intelligence enabled.

Token counts are real, via `SystemLanguageModel.token_count` (added in SDK
0.2.1, hence the floor). Because `token_count` rejects a value and
instructions together, both ends are measured against the session transcript:
`prompt_tokens = <transcript before> + <prompt alone>` and
`completion_tokens = <transcript after> - prompt_tokens`.

Two caveats worth reading before comparing AFM numbers to other backends:
`stream_response` yields cumulative snapshots batching roughly 8-10 tokens, so
`ttft` is time-to-first-*chunk* (~450 ms on an M1 Pro) and derived
inter-token latencies are inter-chunk; and the SDK exposes no variant
selector, so `afm-3` / `afm-3-core` / `afm-3-core-advanced` are run labels
only — the framework's dynamic profile chooses what actually executes.
Bench results record `metadata["engine_info"]` (SDK version, context size,
host chip) so a run can be attributed after the fact.

**Eval results record which rail did the work.** Result rows and summaries
previously carried only `energy_joules` and `power_watts`, so nothing in an
eval artifact distinguished a Neural Engine run from an idle GPU, or a
hardware measurement from a modelled estimate. Rows now include the per-rail
breakdown (`cpu`/`gpu`/`dram`/`ane`/`soc`), `energy_basis`, and
`energy_method`; summaries add `energy_joules_by_rail` alongside both. On a
ToolCall-15 run against AFM the ANE rail is the largest single component —
91.7 J of 223.7 J, against 3.0 J on the GPU — which is now visible in the
file rather than only through live instrumentation.

**ANE and whole-SoC energy** — `EnergySample.ane_energy_joules` existed but
died at the monitor boundary. Apple Neural Engine and a whole-SoC total now
flow through `TelemetryRecord`, the SQLite schema (with an `ADD COLUMN`
migration), the aggregator, `TelemetrySession`, eval `TurnTrace`/`QueryTrace`,
and bench metadata, alongside an `energy_basis` marker (`"soc"` on Apple
Silicon, `"gpu"` elsewhere) so downstream repeats the monitor's choice instead
of guessing. This matters because AFM runs predominantly on the ANE: measured
on an M1 Pro, one generation drew 0.98 J on the ANE against 0.014 J on the
GPU rail — 70x — where an MLX matmul on the same machine drew 8.99 J on the
GPU and nothing on the ANE.

**Vision input for `ultron ask`** — attach images to a query with
`-i`/`--image` (repeatable) or capture the current screen with
`-S`/`--screen`, for vision-capable models such as `gemma3:4b`. Images flow
through `Message.images` into Ollama's `/api/chat` `images` field; text-only
requests are unaffected. A privacy guard warns before any image is sent to a
non-local engine, and the security guardrail now preserves images when it
sanitizes a flagged prompt. Screen capture uses the built-in Windows .NET
stack with `mss`/`Pillow` fallbacks on other platforms. Adds the
`ULTRON_NUM_CTX` environment variable to tune the Ollama context window
(default `16384`).

### Fixed

**Blank neural orb after the HUD re-rendered.** `NeuralOrb.dispose()` called
`loseContext()` on the HUD canvas; a canvas keeps its first WebGL context, so
the next orb on it (React StrictMode, an effect re-run) drew nothing. Only the
throwaway probe canvas loses its context now.

**Memory facts lost on Windows.** `LocalFactStore.list()` and `count()` read the
JSONL file without the cross-process lock. On Windows an open read handle makes
a writer's `os.replace()` raise `PermissionError`, so a concurrent `add()` lost
its fact. Readers now take the same lock as writers.

**Two tests that could not pass on Windows.** The notarization preflight tests
ran WSL's `bash` and decoded its output as cp1252; the tool-timeout test's 3 s
limit also counted a cold `import ultron`.

**Apple Silicon energy was never measured, only modelled.**
`telemetry/energy_apple.py` imported `AppleSiliconMonitor` from
`zeus.device.soc.apple`; no such class has ever existed there. The import
raised on every machine, so the CPU-time fallback -- `wall_clock x TDP x 0.60`
split by four hardcoded ratios -- was the only path that ever ran. It read no
counters and no utilization, so a ten-second sleep and a ten-second generation
produced identical joules, and every Apple Silicon figure in the telemetry DB,
eval traces and `ultron bench` came from it. Renaming the import would not
have helped: `zeus.device.soc` landed on zeus master after the last zeus
release, so no published `zeus-ml` contains it, and `zeus-ml` has no `apple`
extra either. `energy-apple` now installs `zeus-apple-silicon`, the IOReport
extension zeus itself wraps, which needs no root. Measured on an M1 Pro:
8.24 W under load against 3.72 W idle, where the previous code could not tell
the two windows apart.

`AppleEnergyMonitor.available()` now reports `False` when nothing is
measurable, instead of `True` on any Apple Silicon host, so the factory falls
through rather than letting a model masquerade as a measurement. The estimate
remains reachable through the new `telemetry.allow_energy_estimates` setting
and still reports `energy_method = "tdp_estimate"`.

`snapshot()` is implemented for the first time, so `TelemetrySession`'s
background sampler -- the path agentic evals use -- records real readings
rather than the ABC's empty default. Relatedly, `TelemetrySample` hardcoded
`cpu_power_w = 0.0`, which zeroed CPU power in every eval trace on every
platform.

**`apple_fm` shim reported zero token counts.** It hardcoded zeros with a note
that the SDK did not expose counts; SDK 0.2.1 added `token_count`. Zeroed
`completion_tokens` zeroes throughput, `energy_per_output_token_joules` and
`tokens_per_joule` for everything served through the shim. Streaming responses
now also carry `usage` on the final chunk. The install hint no longer tells
users to clone from GitHub -- `apple-fm-sdk` is on PyPI. System messages become
the session's `instructions` rather than being prefixed onto the prompt as
`[System] ...`, which discarded a distinction the SDK draws and inflated the
prompt-token count.

**`scripts/setup-energy-monitor.sh` did not exist**, though
`ultron bench --setup-energy` built a path to it and offered to run it -- so
the offer silently did nothing.

### Security

**WebSocket API keys no longer appear in request URLs.** Browser clients now
send a marked, base64url-encoded credential through
`Sec-WebSocket-Protocol`; programmatic clients can continue to use an
`Authorization: Bearer <key>` handshake header. The encoding only makes the
credential safe for WebSocket protocol syntax and does not encrypt it, so use
`wss://` for remote connections.

The former `?token=<key>` WebSocket authentication path is no longer accepted.
Custom browser clients must migrate to the `ultron.auth.v1` subprotocol
format documented in the API server guide.

## [1.0.2] - 2026-05-24

A patch release that fixes a packaging bug which broke the v1.0.1
wheel on PyPI, silences a noisy startup warning, restores a working
install path while `openjarvis.ai` is down, improves desktop
first-boot diagnostics on Windows, and ships the RAM-detection fix
for Windows that missed the v1.0.1 cutoff.

### Fixed

**`openjarvis/traces/` missing from the v1.0.1 PyPI wheel** (#372).
The `.gitignore` carried an unanchored `traces/` pattern, which
hatchling honored at wheel-build time and matched the runtime module
`src/ultron/traces/` — silently dropping the whole package. Every
fresh `pip install openjarvis==1.0.1` then failed at import with
`ModuleNotFoundError: No module named 'ultron.traces'` on the
first `ultron ask`, learning, or server call. Anchored the pattern to
`/traces/`. Verified: a clean `uv build` now produces a wheel
containing all four `traces/` files.

**`pynvml` deprecation `FutureWarning` on every command** (#389).
Switched the dependency from the legacy `pynvml` package to NVIDIA's
official `nvidia-ml-py` (same `pynvml` module name, no warning shim),
and added defensive `warnings.filterwarnings` at every `import pynvml`
site to suppress the warning even when `pynvml` is pulled in
transitively.

**Windows RAM detection returning `0.0 GB`** (#373). The Windows
branch of `_total_ram_gb()` (via `GlobalMemoryStatusEx`) landed after
the v1.0.1 cutoff, so v1.0.1 users still saw `0.0 GB` from `ultron
init`. Now shipping in the wheel. A new `windows-latest` CI job runs
the real `GlobalMemoryStatusEx` path on every PR as a regression
guard.

**Desktop first-boot hung on "did not become healthy in time"**
(#331). The Tauri boot path ran `uv sync` with stderr discarded and
the exit code ignored, so a failed dependency install surfaced only
as a generic 600-second health-check timeout. Now captures stderr,
checks the exit status, and surfaces the actual `uv sync` error
(with the diagnostic tail) before the long wait. The error-formatting
logic is covered by unit tests.

### Changed

**Install URL moved to GitHub Pages** (#337, #352). The documented
`openjarvis.ai/install.sh` URL was failing with `sslv3 alert
handshake failure` (the domain is community-operated and had a broken
TLS config). The canonical installer is now served from the
project-controlled GitHub Pages site at
`https://codeWithNitish01.github.io/OpenUltron/install.sh`, generated from
the same `scripts/install/install.sh` at docs-build time. The README
also documents the WSL2 path for Windows and the `uv` prerequisite
for the desktop binary, and the installer bails early with a clear
message when run under Git Bash / MSYS2 / Cygwin.

## [1.0.1] - 2026-05-17

A patch release that closes the auto-update gap so the analytics
module added in #351 actually reaches users on the desktop, adds
runtime opt-out for that analytics, fixes the misleading upgrade
hint the CLI was printing, and lands the ACE optimizer alongside
DSPy and GEPA.

### Added

**ACE agent optimizer** (`learning/agents/ace_optimizer.py`). Adds
[ACE](https://github.com/ace-agent/ace) as a third agent-learning
policy alongside DSPy and GEPA. Where DSPy bootstraps few-shot
examples and GEPA evolves prompt populations, ACE evolves a textual
*playbook* of strategies the agent reads at inference time, updated
by a Generator / Reflector / Curator triad. Pick via
`[learning.agent] policy = "ace"`. Setup is manual (ACE isn't on
PyPI and isn't a properly-packaged Python project as of v1.0.1) —
see `docs/learning/ace.md` for the install path and trace-adapter
behavior.

**`ultron self-update`** subcommand. Detects how Ultron was
installed (pip, uv tool, editable git checkout) by inspecting
`ultron.__file__`, then runs the right upgrade command. Supports
`--check` (print the command without running) and `-y` (skip the
confirmation prompt). The post-command "new version available" hint
now points users at this command instead of guessing at the right
flow.

**Desktop auto-update endpoint wired to the rolling
`desktop-latest` GitHub release.** The Tauri updater plugin was
configured on the build side (`createUpdaterArtifacts: true`,
`includeUpdaterJson: true`, signing key in `TAURI_SIGNING_PRIVATE_KEY`)
but inert on the runtime side (`active: false`, `endpoints: []`). The
installed desktop app would never check. Both are now fixed; the app
polls `releases/download/desktop-latest/latest.json` every 30 minutes
and signature-verifies downloads against the minisign pubkey baked
into the app. Full flow, key-rotation runbook, and dev escape hatch
(`OPENJARVIS_NO_UPDATER=1`) documented in `docs/desktop-auto-update.md`.

**Analytics env-var opt-out** (`DO_NOT_TRACK`, `OPENJARVIS_NO_ANALYTICS`).
Tanvir's analytics module (#351) only respected the
`[analytics] enabled` config-file setting. Both env vars are now
honored in `is_analytics_enabled()` and in the install.sh beacon
script. Any truthy value (`1`, `true`, `yes`, `on`) disables for
that process; env opt-out takes precedence over the config file.
Documented under a new "Opting out" section in `docs/telemetry.md`.

### Changed

**Version-check trigger widened.** The "new version available" hint
in `_version_check.py` used to fire only on `{ask, chat, serve}` and
hardcoded the wrong upgrade command (`git pull && uv sync` — only
correct for editable installs). Now fires on every interactive
command (`doctor`, `init`, `quickstart`, `model`, `agents`, `skill`,
`memory`, `bench`, `telemetry`, `config`, `eval`, `optimize`, plus
the original three) and uses install-detection to print the right
upgrade command. Honors `ULTRON_NO_UPDATE_CHECK=1` and `CI=true` to
stay silent in automation.

**Desktop app version bumped 0.1.0 → 1.0.1** across
`tauri.conf.json`, `frontend/package.json`, and
`frontend/src-tauri/Cargo.toml` so the Python and desktop release
streams are aligned and the auto-updater has a real version to
compare against.

### Migration from 1.0.0

- **Importing `is_analytics_enabled`?** Same signature; behavior now
  short-circuits on env opt-out before checking the config. Callers
  that want the raw "is the config flag set" semantic should read
  `cfg.enabled` directly.
- **Editable-git users running `ultron self-update`** get the
  detected `git pull && uv sync` command pointed at their actual
  checkout, not `~/Ultron`. If you'd come to rely on the
  hardcoded path, update your muscle memory.

## [1.0.0] - 2026-05-15

The five-primitive architecture (Intelligence, Engine, Agents,
Tools & Memory, Learning) is now stable, with efficiency and
on-device learning as first-class capabilities alongside accuracy.
Companion blog post:
[From Minions to OpenJarvis: A Retrospective on Two Years in Local AI](https://hazyresearch.stanford.edu/blog/2026-05-19-minions-to-openjarvis-retrospective).

### Highlights

**Five composable primitives.** Intelligence, Engine, Agents, Tools & Memory,
and Learning each sit behind a single typed interface — any slot is
substitutable without touching the rest. The composition layer is
`UltronSystem` in `src/ultron/system.py`, driven by a TOML config.

**Built-in agents across three execution modes.** Eight agents spanning a
single-turn chat baseline, a deep-research agent with inline citations,
a CodeAct-style coder, and a continuous monitor with memory compression
for long-horizon workflows. Execution modes cover on-demand, scheduled,
and continuous.

**Starter presets.** Eight preset configs installable via
`ultron init --preset <name>` bundle an agent with a hardware-appropriate
engine, connectors, and tools. Variants cover Apple Silicon, Linux GPU
servers, and CPU-only laptops, plus a quickstart for LLM-guided spec search.

**Inference engines.** Four first-class local engines (Ollama, vLLM, SGLang,
llama.cpp) and five cloud providers (OpenAI, Anthropic, Google Gemini,
OpenRouter, MiniMax) sit behind a single `Engine` interface. Discovery
in `engine/_discovery.py` picks a sensible default per host.

### Added — hybrid local-cloud capabilities

**Per-query routing via a query-complexity analyzer**
(`src/ultron/learning/routing/complexity.py`). Produces a 0.0–1.0
complexity score with code/math/reasoning signals and a suggested token
budget, populating `RoutingContext` so easy queries stay local and only
queries that need frontier capability escalate.

**LLM-guided spec search** (`src/ultron/learning/spec_search/`).
`SpecSearchOrchestrator` wires diagnose → plan → execute → gate into a
single learning session: a frontier model reads traces, proposes
coordinated edits across all five primitives, and a held-out benchmark
gate (`gate/benchmark_gate.py`, `gate/regression.py`, `gate/cold_start.py`)
accepts only non-regressing edits. Ships with the `spec-search-quickstart`
preset and a runnable tutorial at `examples/ultron/spec_search_quickstart.py`.

**Six hybrid coordination paradigms** in `src/ultron/agents/hybrid/`.
Each paradigm pairs a local student with a frontier cloud teacher under
a different orchestration shape, as `LocalCloudAgent` subclasses:

- `minions` — reactive single-local + single-cloud loop
- `conductor` — static DAG planner
- `advisors` — executor ↔ advisor loop
- `archon` — generate → rank → fuse
- `skillorchestra` — per-query router across local skills
- `toolorchestra` — RL'd local model with a tool pool

A runner CLI (`python -m ultron.agents.hybrid.runner --cell <name>`)
and a 35-cell experiment registry (one TOML per method × benchmark ×
model triple) let researchers run, score, and compare these on equal
footing. Includes a Modal-backed SWE-bench-Verified harness scorer
(`evals/scorers/swebench_harness.py`).

### Added — efficiency as a first-class constraint

**Hardware-agnostic energy telemetry at 50ms resolution** across NVIDIA
(`telemetry/energy_nvidia.py`), AMD (`telemetry/energy_amd.py`), Apple
Silicon (`telemetry/energy_apple.py`), and Intel RAPL
(`telemetry/energy_rapl.py`). Energy, dollar cost, FLOPs, and latency
are treated as evaluation targets alongside accuracy.

**Instrumentation for FLOPs, batch, steady-state, ITL, phase energy, and
vLLM-specific metrics.** Joined per-query by the aggregator
(`telemetry/aggregator.py`) so traces carry accuracy + efficiency together.

### Added — local learning loop

**Closed-loop optimization across the stack** — model weights via SFT
(`learning/intelligence/sft_trainer.py`) and GRPO
(`learning/intelligence/grpo_trainer.py` plus an orchestrator-specific
variant under `learning/intelligence/orchestrator/`), prompts via DSPy
(`learning/agents/dspy_optimizer.py`), agent logic via GEPA
(`learning/agents/gepa_optimizer.py`), and engine + stack configuration
via LLM-guided spec search. `LearningOrchestrator` coordinates triggers
and applies optimizer overlays at discovery time so improvements compound
across primitives.

### Added — cross-framework evaluation

**External agentic-framework evaluation via subprocess.** The
`evals/backends/external/` subpackage wraps Hermes Agent and OpenClaw as
one-shot subprocess backends behind the existing `InferenceBackend` ABC.
The `evals/comparison/` toolkit provides path + commit-pin enforcement
(`third_party.py`), config templating (`make_configs.py`), and LaTeX
table generation (`table_gen.py`).

Ships with a new optional extra `framework-comparison` (depends on
`polars`), a `live_external` pytest marker for integration tests
requiring real foreign-framework installations, and a `ToolOrchestra`
evaluation dataset (`evals/datasets/toolorchestra.py`) alongside the
existing 30+ benchmark suite.

### Added — Skills System (Plans 1, 2A, 2B)

- **Skills core** — every skill is a tool. Skills appear in a system prompt catalog, agents invoke them on demand, content (pipeline results, markdown instructions, or both) gets injected into context.
  - `SkillManifest` + `SkillStep` types with tags, depends, invocation flags, markdown content
  - `SkillManager` — discovery, precedence resolution, catalog XML generation, tool wrapping
  - `SkillTool(BaseTool)` — auto-extracts parameters from step argument templates
  - `SkillExecutor` — sequential pipeline execution with sub-skill delegation
  - Dependency graph with cycle detection, max depth enforcement, capability unions
  - Security: four trust tiers (bundled/indexed/unreviewed/workspace), capability-gated enforcement
  - Skill index module for git-backed registry search

- **agentskills.io spec adoption** — canonical `SKILL.md` format with YAML frontmatter following the [agentskills.io](https://agentskills.io/specification) open standard.
  - `SkillParser` with strict spec validation + tolerant field mapping via `FIELD_MAPPING` table
  - `ToolTranslator` for external tool name translation (Bash -> shell_exec, Read -> file_read, etc.)
  - Source resolvers: `HermesResolver`, `OpenClawResolver`, `GitHubResolver`
  - `SkillImporter` with provenance tracking (`.source` metadata files), optional script import
  - Sourced subdirectory layout (`~/.openjarvis/skills/<source>/<name>/`)

- **Skills learning loop** — trace tagging, pattern discovery, DSPy/GEPA optimization.
  - Trace metadata tagging: `skill`, `skill_source`, `skill_kind` flow through ToolExecutor -> TraceCollector -> TraceStep
  - `SkillDiscovery` wired into `SkillManager.discover_from_traces()` with kebab name normalization
  - `SkillOptimizer` — per-skill DSPy/GEPA wrapper that buckets traces and writes sidecar overlays
  - `SkillOverlay` — sidecar storage at `~/.openjarvis/learning/skills/<name>/optimized.toml`
  - `SkillManager._load_overlays()` applies optimized descriptions + few-shot examples at discovery time
  - `LearningOrchestrator._maybe_optimize_skills()` — opt-in auto-trigger

- **Skills benchmark harness** — 4-condition PinchBench evaluation.
  - I3 fix: `skill_few_shot_examples` wired through SystemBuilder -> `_run_agent` -> `ToolUsingAgent` -> `native_react.REACT_SYSTEM_PROMPT`
  - `SkillBenchmarkRunner` — 4-condition x N-seed x M-task sweep with markdown report
  - `UltronAgentBackend` accepts `skills_enabled` and `overlay_dir` kwargs
  - Conditions: `no_skills`, `skills_on`, `skills_optimized_dspy`, `skills_optimized_gepa`

- **CLI commands:**
  - `ultron skill list` / `info` / `run` / `install` / `sync` / `sources` / `update` / `remove` / `search`
  - `ultron skill discover` — mine traces for recurring tool patterns
  - `ultron skill show-overlay` — inspect optimization output
  - `ultron optimize skills` — run DSPy/GEPA per-skill optimization
  - `ultron bench skills` — run the PinchBench skills benchmark

- **Agent prompt improvement:**
  - `native_react.REACT_SYSTEM_PROMPT` now includes "Using Skills" guidance that teaches agents to distinguish executable vs. instructional skill responses
  - `{skill_examples}` placeholder for optimized few-shot example injection

- **Configuration:**
  - `[skills]` section: `enabled`, `skills_dir`, `active`, `auto_discover`, `auto_sync`, `max_depth`, `sandbox_dangerous`
  - `[[skills.sources]]` section: `source`, `url`, `filter`, `auto_update`
  - `[learning.skills]` section: `auto_optimize`, `optimizer`, `min_traces_per_skill`, `optimization_interval_seconds`, `overlay_dir`
  - `SkillSourceConfig` and `SkillsLearningConfig` dataclasses

- **Documentation:**
  - `docs/user-guide/skills.md` — comprehensive user guide
  - `docs/architecture/skills.md` — technical deep-dive
  - `docs/tutorials/skills-workflow.md` — end-to-end tutorial
  - `docs/getting-started/configuration.md` — expanded with skills config sections
  - `CLAUDE.md` — updated architecture section

### Examples & Tutorials

- `examples/ultron/spec_search_quickstart.py` — runnable end-to-end
  LLM-guided spec search session.
- `docs/user-guide/llm-guided-spec-search.md` — paper-aligned user guide.
- `docs/architecture/learning.md` — Learning primitive deep-dive covering
  routing, spec search, optimizers, and the orchestrator.
- `docs/tutorials/` — code-companion, deep-research, messaging-hub,
  scheduled-ops, and skills-workflow walkthroughs.
- `src/ultron/agents/hybrid/registry/*.toml` — 35-cell registry of
  paradigm × benchmark × model experiments.

### Migration from 0.x

- **`learning/distillation/` is now `learning/spec_search/`.** The
  subsystem was renamed to match the LLM-guided spec search semantics
  documented in the companion paper. Update any imports
  (`from ultron.learning.distillation.*` →
  `from ultron.learning.spec_search.*`). The `ultron distillation`
  CLI command is removed; use `spec_search`-prefixed config keys instead.
- **`_third_party.toml` no longer ships default paths.** Set
  `HERMES_AGENT_PATH` and `OPENCLAW_PATH` env vars to point at your
  local checkouts before running the framework-comparison harness;
  missing or empty paths now raise `ThirdPartyNotFoundError` with an
  actionable hint.
- **Engine `generate_full` return shape extended.**
  `UltronAgentBackend.generate_full` and `UltronDirectBackend.generate_full`
  now return the spec §6.2 extended fields (`energy_joules`,
  `peak_power_w`, `tool_calls`, `turn_count`, `framework`,
  `framework_commit`, `error`). Existing callers that didn't read these
  fields are unaffected; new callers can rely on cross-framework parity.

### Fixed

- **Trace metadata flow** — `ToolResult.metadata` now propagates through `TOOL_CALL_END` event to `TraceStep.metadata` (was silently dropped at the event-bus boundary).
- **TaintSet JSON serialization** — `ToolExecutor._json_safe_metadata()` filters non-JSON-serializable values (like `TaintSet`) from event payloads before they reach `TraceStore`.
- **Non-dict YAML frontmatter** — source resolvers handle `yaml.safe_load()` returning a string instead of a dict (discovered on real OpenClaw imports).
- **OpenClaw category/name queries** — `ultron skill install openclaw:owner/slug` now correctly splits into category + name match.
- **SkillDiscovery trace compatibility** — `_extract_tool_sequence` reads from `step.input["tool"]` (the actual `TraceStep` format), not the nonexistent `step.tool_name` attribute.
- **LearningOrchestrator skill trigger** — `_maybe_optimize_skills` runs BEFORE the SFT-data short-circuit (skills are tagged via trace metadata, not mined as SFT pairs).
- **PinchBenchScorer constructor** — `SkillBenchmarkRunner` constructs `PinchBenchScorer(judge_backend, model)` instead of no-args.
- **EvalRunner results access** — reads per-task data from `eval_runner.results` property, not nonexistent `summary.results`.
