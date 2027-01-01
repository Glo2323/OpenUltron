# Projects and coding agents

Ultron can keep track of your projects, run their tests, give work to coding agents
(Claude Code, OpenCode or a local model) and tell you what really happened. You can
do all of it by talking, by typing, on the **Projects** page or in a terminal.

!!! note "What has been tried"
    Tested on Linux and on one Windows 11 PC, there with the real Claude Code. Run the
    [live check](#check-it-on-your-pc) to see it work on yours. The
    [report](../development/projects-report.md) lists what is and isn't tested.

## Set it up

1. Start Ultron as usual and open **Projects** in the sidebar.
2. Approve the folder that holds your projects. Ultron can't read or change files
   anywhere else. A whole drive, your home folder and system folders are refused.
3. Projects found there are listed under **Add projects**. Choose **Add** for each one
   you want.
4. For Claude: install [Claude Code](https://code.claude.com/docs/en/setup), run
   `claude auth login` in a terminal. Ultron uses that sign-in and never sees
   your password. If Claude isn't on your `PATH`, set `ULTRON_CLAUDE_BIN` to it.
   In PowerShell, type `claude.cmd auth login`: Windows may block the script version.
5. Git must be installed. Agents work on a separate copy, which needs a project in Git
   with at least one commit. Without that, an agent changes the project directly,
   after a backup, and Ultron asks you first.

## What to say

| Say | What happens |
|---|---|
| Check with Claude and tell me how my project is going | Real task states, tests and Git facts, with Claude's words kept apart |
| Check what Claude is working on | Tasks Ultron gave Claude, and whether a process is alive |
| Run the tests on calc | Runs the project's own test command |
| Find the error and fix it. Once fixed, try to rerun | Ultron sees it through by himself, see below |
| Did you fix it? | How far that is, from what was recorded |
| Go on | Continues a task that stopped to ask you |
| Fix the build errors | Gives the failure's log to an agent and tests the outcome |
| Review the latest changes | A read-only review with findings to pick from |
| Implement all | Gives the findings to Claude |
| Merge it | Brings finished work into your project, after a yes |
| Tell me when Claude finishes | Turns that alert on |
| Show my unfinished projects | Projects with open work |
| Organize my development folder | Shows a plan first, moves after a yes |
| Undo the last change | Puts files back |
| Work on calc by yourself with Claude: add a mul function | Ultron manages the goal alone |
| Get calc to production level | The same, in rounds until nothing is missing |
| Start on that | Starts what he just offered to build |
| Do better, find out why it failed | He takes a failed job up again, another way |
| What is next in calc | What is done and left, without a made-up date |
| How are you doing with calc | How far that job is |
| Stop managing calc | Ends it and keeps the finished steps on their branch |
| I give you a B+ because you were fast | Grades his last job |
| Show me your report card | All his grades |
| What's new on GitHub | Open pull requests and their checks |
| What did Claude say in calc | When you two last talked there, and where to read it |
| Stop everything | Emergency stop |

These need no AI model. Ask for anything else in your own words.

## Find an error, fix it and run it again

Say "find the error and fix it", "get calc running again", or press **Find and fix** on
the project's page. That one request covers the whole task. Ultron:

1. Runs the build, the tests and the app. For the app he wants to see it answer: a
   process that is only alive doesn't count.
2. Reads what failed and says what kind of failure it is.
3. Repairs what isn't code himself: missing packages the project already lists, a port
   held by an older copy, a missing `.env`, the project's own database in Docker, its own
   migration script. If another program uses the database's port, he moves the project's
   database and leaves the other one alone.
4. Gives errors in the code to Claude, then OpenCode, then a local model, on a separate
   copy. Only a change that passes there comes into your project, and one that doesn't
   help is taken back.
5. Checks everything again, and leaves the app running when it works.

Every way is tried once, with at most three tries by an agent. When Claude's limit is
reached he waits and tries again later. A restart of Ultron doesn't lose the task. If
only you can help, he says what he wanted to do, what failed, what is left and what he
needs. When your project had no unsaved changes, the fix is saved as a commit on your PC.
It is never pushed.

**See it work.** "Give me a live demo of my project" starts the app when it isn't running,
opens it in your browser and tells what it answers. He only reads, asks nothing outside
this PC, and leaves out addresses that sound as if they change something.

When finished work still waits for your merge, he shows that new version. It runs in a copy
of its own on a free port, and he tells what was done and which addresses are new. Nothing
of your `.env` goes into it, so it doesn't know your database, mail or accounts. If the project needs
PostgreSQL, it gets an empty one in Docker for the demo only, from an image that is
already on your PC. Only the command that starts the project runs, not separate workers.
The demo closes after an hour, or when you say "stop the demo". Say "demo of the current
version" to see what is in your project now. Projects that need another database, or keys
of other services, can't be shown this way yet; he then says why. "Review the changes" looks at that waiting work.

**Ask for a change.** "In my-app, add a page that shows the version" goes to your main
partner in exactly your words, or to the other one when that one can't work. It is done on a separate branch, Ultron
runs your tests on it, and it comes into your project when you say merge.

When his own AI model doesn't answer in the middle of a task, he tries again and then says
what isn't finished, instead of guessing. Say "go on", or "give it to OpenCode".

**No question twice.** What you said yes to isn't asked again for the same request. A new
request, or a file that changed since, needs a new yes.

**One approval for a task.** "I authorize any steps, you don't have to ask me" covers
ordinary work in that project for two hours: its own scripts, listed packages, tests and
checks, starting its Docker services, and local commits. It never covers publishing,
deploying, deleting, new packages, resetting Git or a database, files outside the
project, or a script that changed after you said it. Those still ask, one by one.

**Settings and passwords.** From an `.env` file Ultron passes on names and kinds only,
such as "secret, set, 32 characters". The values stay on your PC, and they are removed
from every command's output before an AI model sees it.

## Your main coding partner

OpenCode does the work on your projects: it plans, builds and reviews. Claude can do
everything it can, and you choose:

- Say "switch to Claude" or "switch to OpenCode", or pick one at the top of the Projects
  page. A job that is going on continues with the new partner from its next step.
- Name one for a single job: "fix the login with Claude".
- Ask "who is your main partner".

When your partner can't work, because of a sign-in, a limit or a missing program, the
other one stands in and Ultron tells you. If you named one for the job, he tells you and waits.

On the Projects page you also pick OpenCode's model. Without a choice OpenCode takes the
model it used last, which can be a small free one: fine for small changes, weak at large ones. Ultron runs OpenCode in a separate copy
of the project, and it may only change files there and run that project's checks. Your
code goes to the provider of the model you pick; models under `ollama/` stay on your PC.
OpenCode stops when it says nothing for 15 minutes, which is how some limits look.

## Let Ultron manage a project

Give him a goal, or none to let him fix what matters most. Your order is his go-ahead.
If only the AI model came up with it, he asks first. Then:

1. Your coding partner reads the project and makes a plan of at most five steps.
2. It does one step at a time, on a separate branch. Each step builds on the last.
3. Ultron checks every step and runs your project's tests. Work that fails goes back
   once. When it fails again, your partner finds out why and plans another way, up to three
   times. You hear about each step.
4. A fresh session compares the result with the goal. What it finds broken or
   missing gets one round of repairs. A big goal such as "to production level" then
   goes into another round, up to four, until nothing is missing.
5. Ultron reports, and you decide whether to merge.

He never merges, pushes, publishes or installs anything for it. He manages one project
at a time. With Claude the work counts towards your Claude plan. The project needs Git with a first
commit. Without tests he can't tell whether the work runs, and he says so.

Grade him from A+ to F, in words or on the Projects page, and say why. Your last five
comments go along with the next plan. After a C- or worse for a job that got stuck
he starts again by himself, twice at most, from the last step that passed.

## GitHub

For projects with a GitHub address Ultron looks every half hour and tells you about new
and merged pull requests and failed checks. Open ones are in the morning brief. He only
reads. Public repositories need no sign-in, but GitHub then allows about 60 questions an
hour. For private ones, install the [GitHub CLI](https://cli.github.com) and run
`gh auth login`.

## Your conversations with Claude

A project's page can show your last conversation with Claude Code in that folder. Only
this PC shows it, known keys and passwords are blacked out, and it isn't sent to an AI
model. That is also why Ultron doesn't read it aloud: his usual voice is made online.
Chats on claude.ai aren't kept on your PC, so he can't show those.

### What Ultron and an agent say to each other

Every task under **Agent tasks** has a **Show the chat** button, and so does a task under
**Running now**. It shows what Ultron asked, what the agent answered and each thing it
does, such as "Changes app.py", and follows along while it works. If a check failed,
you see how Ultron sent the work back. Only this PC shows it. For Claude it is
Claude Code's own record, so an old chat can be gone; for OpenCode Ultron keeps one for a
while. Then, and for a local model, you see the request and the last answer.

## Your projects on claude.ai

Ultron can't open claude.ai. Claude can leave him a short status note instead: one file,
`status.json`, in a private GitHub repository of yours. It names each job, how it stands
and what waits for you, and holds no conversation. Follow it under **Projects → On
claude.ai**. The PC needs a Git sign-in that can read the repository.

Ask "check the status of my projects" and he answers for this PC and for claude.ai. He
looks every ten minutes, tells you when a job starts to wait for you, and has it in the
morning brief. The note is only as fresh as Claude's last change to it, so he says how
old it is. With **Ultron may talk about it** off, its text stays on the Projects page.

```json
{
  "updated": "2026-12-31T16:00:00Z",
  "projects": [{
    "name": "My app",
    "jobs": [{
      "title": "Add a login page", "state": "needs_you", "now": "Built and tested.",
      "needs": "Merge pull request 4.", "updated": "2026-12-31T15:40:00Z"
    }]
  }]
}
```

A state is `working`, `needs_you`, `review`, `done`, `failed` or `paused`.

## What the states mean

| State | Meaning |
|---|---|
| Not started | Recorded, not handed over |
| Queued | Waiting. No process is working on it |
| Running | A process was found alive just now |
| Blocked | It waits for you. The reason is shown |
| Completed | The agent ended and left something readable, but no test proved it |
| Verified | Ultron ran the project's tests on this work and they passed |
| Failed | It ended without a usable result |
| Unknown | The worker is gone and left no result. Ultron doesn't guess |
| Cancelled | You ended it |

Verified means that the project's tests passed. It can't mean more than those tests check.

## Permissions

**Projects → Permissions and alerts** has one switch for each kind of action.

| Permission | Starts as |
|---|---|
| Read files, create and change files | Allowed, in approved folders |
| Delete files | Asks. Files go to Ultron's own bin and can be put back |
| Run a project's own commands | Allowed |
| Install packages | Asks |
| Run any other command | Asks with the exact command, unless you authorized the task it belongs to. Reading and searching never ask |
| Push, publish or deploy | Always asks |
| Work with Claude, OpenCode, a local model | Allowed |
| Bring an agent's work into your project | Asks |
| Control apps, use Ultron's browser | Allowed. Risky clicks still ask |
| Send email | Always asks |
| Sleep, restart or shut down | Always asks |

"Always asks" can be switched off but never approved in advance. To cut Ultron off from
Claude, set **Work with Claude** to off. Cancel tasks you already gave on the project's
own page.

Some commands never run, even with a yes: administrator tools (`sudo`, `runas`),
disk, registry, firewall and account tools. Do those yourself.

**Stop everything** ends all agents and commands and refuses new ones, also after a
restart, until you release it.

## Alerts

Ultron says alerts on the PC and can send them to Telegram, your paired phone and your
own email. Email is off until you turn it on. The same alert isn't repeated for 24
hours. Choose the kinds, the channels and quiet hours on the same page. Critical errors
come through quiet hours.

Whatever Ultron says on his own is also in the transcript of the Ultron window, whichever
app spoke it.

## While he works

After his answer the status in the Ultron window says what goes on in the background:

- **Working**: he or a coding agent is at it, for example "calc: running the tests".
- **Waiting**: he goes on by himself later, for example when Claude's limit is over.
- **Needs you**: he stopped, and the line says what he needs.
- **Standby**: nothing is open.

An app he started for you that simply keeps running doesn't count as work.

## In a terminal

```bash
ultron projects add M:/Projects/my-app
ultron projects list
ultron projects show my-app
ultron projects run test my-app
ultron projects agents
ultron projects ask claude review "Find bugs" --project my-app
ultron projects task
ultron projects permissions claude deny
ultron projects stop-all
ultron projects release
```

## Check it on your PC

This makes a small project with a bug in a temporary folder, has your real Claude review
and repair it, and opens and closes Notepad. Your data and projects aren't touched. It
uses a little of your Claude plan.

```bash
.venv/Scripts/python.exe scripts/live_check.py
```

Add `--no-claude`, `--no-desktop`, `--no-manage` or `--opencode` to choose the parts.

## When something is off

| You see | Do this |
|---|---|
| Claude Code isn't signed in | Run `claude auth login`, then retry the task |
| Folder isn't approved | Approve it on the Projects page |
| Uncommitted changes in the same files | Commit them, then merge again |
| It conflicts with newer changes | Your project was left as it was. Give the agent the task again |
| Everything is stopped | Say "release the emergency stop" |
