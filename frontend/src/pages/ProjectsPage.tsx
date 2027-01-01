import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { ArrowLeft, CircleStop, FolderPlus, GitBranch, Play, RefreshCw } from 'lucide-react';
import {
  ago, call, checkText, GRADES, ProjectError,
  type Agent, type Assignment, type Card, type Chat, type Conversation, type Elsewhere, type Job, type Notifications, type Overview, type Partners, type Permissions, type Report, type Run, type State, type Task,
} from '../lib/projects';

const COLOR: Record<State, string> = {
  Running: 'var(--color-accent)',
  Verified: 'var(--color-success)',
  Completed: 'var(--color-success)',
  Blocked: 'var(--color-warning)',
  Unknown: 'var(--color-warning)',
  Failed: 'var(--color-error)',
  Queued: 'var(--color-text-secondary)',
  'Not started': 'var(--color-text-tertiary)',
  Cancelled: 'var(--color-text-tertiary)',
};
const box = { background: 'var(--color-surface)', border: '1px solid var(--color-border)' };
const field = { background: 'var(--color-input-bg)', border: '1px solid var(--color-input-border)', color: 'var(--color-text)' };
const dim = { color: 'var(--color-text-secondary)' };

type Act = (work: () => Promise<unknown>) => Promise<void>;

function Badge({ state }: { state: State }) {
  return (
    <span className="text-xs font-medium inline-flex items-center gap-1.5 shrink-0" style={{ color: COLOR[state] }}>
      <span aria-hidden className="w-2 h-2 rounded-full" style={{ background: COLOR[state] }} />
      {state}
    </span>
  );
}

function Button({ children, onClick, tone, disabled }: { children: ReactNode; onClick: () => void; tone?: 'main' | 'danger'; disabled?: boolean }) {
  const style = tone === 'main'
    ? { background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: '1px solid transparent' }
    : { background: 'var(--color-bg-secondary)', color: tone === 'danger' ? 'var(--color-error)' : 'var(--color-text)', border: '1px solid var(--color-border)' };
  return (
    <button
      type="button" onClick={onClick} disabled={disabled} style={style}
      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer disabled:opacity-50 disabled:cursor-default"
    >
      {children}
    </button>
  );
}

function Section({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="rounded-xl p-4 min-w-0" style={box}>
      <h2 className="text-sm font-semibold" style={{ color: 'var(--color-text)' }}>{title}</h2>
      {note && <p className="text-xs mt-0.5" style={{ color: 'var(--color-text-tertiary)' }}>{note}</p>}
      <div className="mt-3 text-sm flex flex-col gap-2" style={dim}>{children}</div>
    </section>
  );
}

export function ProjectCard({ card, onOpen }: { card: Card; onOpen: () => void }) {
  return (
    <button type="button" onClick={onOpen} className="rounded-xl p-4 text-left cursor-pointer flex flex-col gap-2 min-w-0" style={box}>
      <span className="flex items-center justify-between gap-3 w-full">
        <span className="font-semibold truncate" style={{ color: 'var(--color-text)' }}>{card.name}</span>
        <Badge state={card.state} />
      </span>
      <span className="text-xs truncate w-full" style={{ color: 'var(--color-text-tertiary)' }} title={card.path}>{card.path}</span>
      <span className="text-xs" style={dim}>{[...card.languages, ...card.frameworks].slice(0, 5).join(', ') || 'No code found yet'}</span>
      <span className="text-xs" style={dim}>
        {card.missing ? 'Its folder is gone.' : `Tests: ${checkText(card.test)}.`}
        {card.open_tasks > 0 && ` ${card.open_tasks} open task${card.open_tasks === 1 ? '' : 's'}.`}
        {card.failed_tasks > 0 && ` ${card.failed_tasks} failed.`}
      </span>
      <span className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Active {ago(card.last_activity)}</span>
    </button>
  );
}

const OPEN_TASK = ['Queued', 'Running', 'Blocked', 'Unknown', 'Not started'];

export function ChatLines({ chat }: { chat: Chat }) {
  return (
    <>
      {!chat.whole && <p className="text-xs">Only the request and the answer so far are here. {chat.agent === 'Claude' || chat.agent === 'OpenCode' ? 'There is no chat saved for this task, or the agent hasn’t started writing yet.' : `${chat.agent} keeps no chat that Ultron can show.`}</p>}
      {chat.left_out && <p className="text-xs">The start is left out, because this chat is long.</p>}
      {chat.said.map((s, i) => (s.who === 'step'
        ? <p key={i} className="text-xs break-words pl-3" style={{ color: 'var(--color-text-tertiary)' }}>{s.text}</p>
        : (
          <p key={i} className="text-xs whitespace-pre-wrap break-words"><b style={{ color: 'var(--color-text)' }}>{s.who === 'ultron' ? 'Ultron' : chat.agent}</b>{s.ts && ` (${ago(s.ts)})`} {s.text}</p>
        )))}
    </>
  );
}

/** The chat of one task, read again every two seconds while the agent works. */
export function TaskChat({ task }: { task: Task }) {
  const [shown, setShown] = useState(false);
  const [chat, setChat] = useState<Chat | null>(null);
  const [error, setError] = useState('');
  const area = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const going = OPEN_TASK.includes(task.state);
  useEffect(() => {
    if (!shown) return;
    let live = true;
    const read = () => {
      if (document.hidden) return;
      call<Chat>(`tasks/${task.id}/chat`)
        .then((c) => { if (live) { setChat(c); setError(''); } })
        .catch((e: Error) => { if (live) setError(e.message); });
    };
    read();
    const timer = going ? setInterval(read, 2000) : undefined;
    return () => { live = false; clearInterval(timer); };
  }, [shown, going, task.id, task.state]);
  useEffect(() => {
    // Follow the newest words, unless the user scrolled up to read.
    if (atEnd.current && area.current) area.current.scrollTop = area.current.scrollHeight;
  }, [chat]);
  return (
    <>
      <div><Button onClick={() => { atEnd.current = true; setShown(!shown); }}>{shown ? 'Hide the chat' : `Show the chat with ${task.agent}`}</Button></div>
      {shown && error && <p role="alert" className="text-xs">{error}</p>}
      {shown && !chat && !error && <p className="text-xs">Opening the chat…</p>}
      {shown && chat && (
        <div
          ref={area} className="flex flex-col gap-2 max-h-96 overflow-auto rounded-lg p-3" style={{ background: 'var(--color-code-bg)' }}
          tabIndex={0} role="region" aria-label={`Chat between Ultron and ${task.agent}`}
          onScroll={(e) => { const a = e.currentTarget; atEnd.current = a.scrollHeight - a.scrollTop - a.clientHeight < 40; }}
        >
          <ChatLines chat={chat} />
          {task.state === 'Running' && <p className="text-xs" style={{ color: 'var(--color-accent)' }}>{task.why || 'Still going on.'}</p>}
        </div>
      )}
    </>
  );
}

export function TaskCard({ task, act, busy }: { task: Task; act: Act; busy: boolean }) {
  const [picked, setPicked] = useState<number[]>([]);
  const open = OPEN_TASK.includes(task.state);
  const stuck = task.state === 'Blocked' || task.state === 'Unknown';
  const send = (action: string, body: unknown = {}) => () => void act(() => call(`tasks/${task.id}/${action}`, body));
  return (
    <article className="rounded-lg p-3 flex flex-col gap-2" style={{ background: 'var(--color-bg-secondary)' }}>
      <div className="flex items-start justify-between gap-3">
        <span className="min-w-0 break-words" style={{ color: 'var(--color-text)' }}>{task.agent}: {task.title}</span>
        <Badge state={task.state} />
      </div>
      {task.why && <p className="text-xs break-words">{task.why}</p>}
      {task.checks.length > 0 && (
        <p className="text-xs">
          Checked by Ultron: {task.checks.map((c) => `${c.check} ${c.passed ? 'passed' : 'did not pass'}`).join(', ')}.
        </p>
      )}
      {task.files.length > 0 && (
        <p className="text-xs break-words">
          {task.files.length} file{task.files.length === 1 ? '' : 's'} changed: {task.files.slice(0, 6).join(', ')}
          {task.merged ? '. In your project.' : task.branch ? `. On branch ${task.branch}, not in your project yet.` : '.'}
        </p>
      )}
      {task.findings.length > 0 && (
        <fieldset className="flex flex-col gap-1.5">
          <legend className="text-xs mb-1">What {task.agent} reports. Tick what you want implemented:</legend>
          {task.findings.map((f, i) => (
            <label key={i} className="text-xs flex gap-2 items-start cursor-pointer">
              <input
                type="checkbox" checked={picked.includes(i + 1)} className="mt-0.5"
                onChange={(e) => setPicked(e.target.checked ? [...picked, i + 1] : picked.filter((n) => n !== i + 1))}
              />
              <span className="min-w-0 break-words">
                <b>{f.severity}</b> {f.file}{f.line ? `:${f.line}` : ''}{f.located === false && ' (that place doesn’t exist)'}: {f.problem}
              </span>
            </label>
          ))}
        </fieldset>
      )}
      {task.agent_said && (
        <details className="text-xs">
          <summary className="cursor-pointer">What {task.agent} says (not checked)</summary>
          <p className="mt-1 whitespace-pre-wrap break-words">{task.agent_said}</p>
        </details>
      )}
      <TaskChat task={task} />
      <div className="flex flex-wrap gap-2">
        {stuck && <Button tone="main" disabled={busy} onClick={send('retry')}>Go on</Button>}
        {open && <Button disabled={busy} onClick={send('cancel')}>Cancel</Button>}
        {task.can_merge && <Button tone="main" disabled={busy} onClick={send('merge')}>Merge into my project</Button>}
        {picked.length > 0 && (
          <>
            <Button tone="main" disabled={busy} onClick={send('approve', { findings: picked, agent: task.next_agent || 'opencode' })}>
              Give to {task.next_agent === 'claude' ? 'Claude' : task.next_agent === 'local' ? 'the local model' : 'OpenCode'}
            </Button>
            {task.next_agent !== 'claude' && <Button disabled={busy} onClick={send('approve', { findings: picked, agent: 'claude' })}>Give to Claude</Button>}
          </>
        )}
        {!open && task.branch && !task.dropped && (
          <Button
            tone="danger" disabled={busy}
            onClick={() => {
              const lost = task.merged ? '' : ' It was never merged, so the work is lost.';
              if (window.confirm(`Delete the separate copy of “${task.title}”?${lost}`)) send('discard')();
            }}
          >
            Delete its copy
          </Button>
        )}
      </div>
    </article>
  );
}

/** Who gets the user's projects, and with which model. */
export function Partner({ now, act, busy, onChange }: { now: Partners; act: Act; busy: boolean; onChange: () => Promise<void> }) {
  const save = (body: { agent?: string; model?: string }) => void act(async () => { await call('partner', body); await onChange(); });
  const chosen = now.agents.find((a) => a.agent === now.partner);
  return (
    <Section title="Main coding partner" note="Plans and builds your projects with Ultron. Name the other one for a single job, such as “fix the login with Claude”.">
      <div role="radiogroup" aria-label="Main coding partner" className="flex flex-wrap gap-2">
        {[['opencode', 'OpenCode'], ['claude', 'Claude']].map(([agent, name]) => (
          <button
            key={agent} type="button" role="radio" aria-checked={now.partner === agent} disabled={busy} onClick={() => save({ agent })}
            className="px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer disabled:opacity-50"
            style={now.partner === agent
              ? { background: 'var(--color-accent)', color: 'var(--color-on-accent)', border: '1px solid transparent' }
              : { background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}
          >
            {name}
          </button>
        ))}
      </div>
      {chosen && !chosen.ready && <p className="text-xs" style={{ color: 'var(--color-warning)' }}>{chosen.why} Until then the other one stands in.</p>}
      {now.partner === 'opencode' && now.models.length > 0 && (
        <label className="text-xs flex flex-wrap gap-2 items-center">
          OpenCode’s model
          <select value={now.model} disabled={busy} onChange={(e) => save({ model: e.target.value })} className="rounded-lg px-2 py-1.5 max-w-full" style={field}>
            <option value="">The one OpenCode used last</option>
            {now.models.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        </label>
      )}
    </Section>
  );
}

function NewTask({ report, agents, partner, act, busy }: { report: Report; agents: Agent[]; partner: string; act: Act; busy: boolean }) {
  const [picked, setAgent] = useState('');
  const agent = picked || partner;
  const [kind, setKind] = useState<'review' | 'build'>('review');
  const [then, setThen] = useState('');
  const [request, setRequest] = useState('');
  const chosen = agents.find((a) => a.agent === agent);
  const send = () => act(async () => {
    const body = { project_id: report.project.id, agent, kind, request, next_agent: kind === 'review' ? then : '' };
    try {
      await call('tasks', body);
    } catch (e) {
      if (!(e instanceof ProjectError && e.status === 409 && window.confirm(`${e.message} Go on?`))) throw e;
      await call('tasks', { ...body, in_place: true });
    }
    setRequest('');
  });
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-2 text-xs items-center">
        <select aria-label="Agent" value={agent} onChange={(e) => setAgent(e.target.value)} className="rounded-lg px-2 py-1.5" style={field}>
          {agents.map((a) => <option key={a.agent} value={a.agent}>{a.name}</option>)}
        </select>
        <select aria-label="Kind of task" value={kind} onChange={(e) => setKind(e.target.value as 'review' | 'build')} className="rounded-lg px-2 py-1.5" style={field}>
          <option value="review">Review, changes nothing</option>
          <option value="build">Change files, on its own branch</option>
        </select>
        {kind === 'review' && (
          <select aria-label="Who implements what you approve" value={then} onChange={(e) => setThen(e.target.value)} className="rounded-lg px-2 py-1.5" style={field}>
            <option value="">Then nothing</option>
            {agents.map((a) => <option key={a.agent} value={a.agent}>Then {a.name} implements what I approve</option>)}
          </select>
        )}
      </div>
      <textarea
        aria-label="What to do" value={request} onChange={(e) => setRequest(e.target.value)} rows={3} maxLength={6000}
        placeholder={kind === 'review' ? 'What should it look at?' : 'What should it change?'}
        className="rounded-lg px-3 py-2 text-sm w-full" style={field}
      />
      {chosen && !chosen.ready && <p className="text-xs" style={{ color: 'var(--color-warning)' }}>{chosen.why}</p>}
      <div><Button tone="main" disabled={busy || !request.trim() || (chosen ? !chosen.ready : false)} onClick={() => void send()}>Give the task</Button></div>
    </div>
  );
}

/** Ultron's own job: what he reached, by his checks, and the user's grade for it. */
const MARK: Record<string, string> = { failed: '✕', recovered: '↻', verified: '✓', completed: '✓', authorized: '●', asked: '?', stopped: '■', waiting: '…' };

export function AssignmentCard({ task, act, busy }: { task: Assignment; act: Act; busy: boolean }) {
  return (
    <article className="rounded-lg p-3 flex flex-col gap-2" style={{ background: 'var(--color-bg-secondary)' }}>
      <div className="flex items-start justify-between gap-3">
        <span className="min-w-0 break-words" style={{ color: 'var(--color-text)' }}>{task.objective}</span>
        <span className="text-xs font-medium shrink-0" style={{ color: task.open ? 'var(--color-accent)' : task.state === 'Done' ? 'var(--color-success)' : 'var(--color-warning)' }}>{task.state === 'Blocked' ? 'Needs you' : task.state}</span>
      </div>
      <p className="text-xs break-words">{task.say}</p>
      <details className="text-xs" open={task.open}>
        <summary className="cursor-pointer">What he did ({task.history.length} steps)</summary>
        <ol className="flex flex-col gap-1 mt-2 max-h-72 overflow-auto" tabIndex={0} aria-label="Steps">
          {task.history.map((h, i) => (
            <li key={i} className="break-words"><span aria-hidden>{MARK[h.state] ?? '·'}</span> <b>{h.state}</b> {h.text}</li>
          ))}
        </ol>
      </details>
      <div className="flex flex-wrap gap-2">
        {task.open && <Button disabled={busy} onClick={() => void act(() => call(`assignments/${task.id}/stop`, {}))}>Stop</Button>}
        {(task.state === 'Blocked' || task.state === 'Waiting') && <Button tone="main" disabled={busy} onClick={() => void act(() => call(`assignments/${task.id}/go-on`, {}))}>Go on now</Button>}
      </div>
    </article>
  );
}

function Repair({ report, act, busy }: { report: Report; act: Act; busy: boolean }) {
  return (
    <Section title="Find what is wrong and fix it" note="He checks the build, the tests and the running app, repairs what fails and checks again. One click covers the ordinary steps. He still asks before anything that is published, deleted or leaves this project.">
      {!report.assignments.some((a) => a.open) && (
        <div><Button tone="main" disabled={busy} onClick={() => void act(() => call(`projects/${report.project.id}/repair`, {}))}>Find and fix</Button></div>
      )}
      {report.assignments.map((a) => <AssignmentCard key={a.id} task={a} act={act} busy={busy} />)}
    </Section>
  );
}

export function JobCard({ job, act, busy }: { job: Job; act: Act; busy: boolean }) {
  const [grade, setGrade] = useState(job.grade);
  const [comment, setComment] = useState(job.comment);
  const marks = { waiting: '○', done: '✓', failed: '✕' };
  return (
    <article className="rounded-lg p-3 flex flex-col gap-2" style={{ background: 'var(--color-bg-secondary)' }}>
      <div className="flex items-start justify-between gap-3">
        <span className="min-w-0 break-words" style={{ color: 'var(--color-text)' }}>{job.goal}</span>
        <span className="text-xs font-medium shrink-0" style={{ color: job.open ? 'var(--color-accent)' : job.state === 'Done' ? 'var(--color-success)' : 'var(--color-warning)' }}>{job.state}</span>
      </div>
      {job.steps.length > 0 && (
        <ol className="text-xs flex flex-col gap-1">
          {job.steps.map((s, i) => (
            <li key={i} className="break-words">
              <span aria-hidden>{job.state === 'Working' && i === job.at ? '▸' : marks[s.state]}</span> {s.title}
              {s.state === 'done' && (s.tested ? ' (tests passed)' : ' (no tests to run)')}
              {s.state === 'failed' && ` (failed after ${s.tries} tries)`}
            </li>
          ))}
        </ol>
      )}
      <p className="text-xs break-words">{job.say}</p>
      <div className="flex flex-wrap gap-2 items-center">
        {job.open && <Button disabled={busy} onClick={() => void act(() => call(`jobs/${job.id}/stop`, {}))}>Stop</Button>}
        {job.merge_task && <Button tone="main" disabled={busy} onClick={() => void act(() => call(`tasks/${job.merge_task}/merge`, {}))}>Merge into my project</Button>}
      </div>
      {!job.open && (
        <form
          className="flex flex-wrap gap-2 items-center"
          onSubmit={(e) => { e.preventDefault(); void act(() => call(`jobs/${job.id}/grade`, { grade, comment })); }}
        >
          <select aria-label="Grade" value={grade} onChange={(e) => setGrade(e.target.value)} className="rounded-lg px-2 py-1.5 text-xs" style={field}>
            <option value="">Grade</option>
            {GRADES.map((g) => <option key={g} value={g}>{g}</option>)}
          </select>
          <input
            aria-label="Why this grade" value={comment} onChange={(e) => setComment(e.target.value)} maxLength={500}
            placeholder="Why? He uses it in the next plan" className="rounded-lg px-3 py-1.5 text-xs flex-1 min-w-40" style={field}
          />
          <button type="submit" disabled={busy || !grade || (grade === job.grade && comment === job.comment)} className="px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer disabled:opacity-50 disabled:cursor-default" style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)' }}>
            {job.grade ? 'Change grade' : 'Give grade'}
          </button>
        </form>
      )}
    </article>
  );
}

function Manage({ report, act, busy }: { report: Report; act: Act; busy: boolean }) {
  const [goal, setGoal] = useState('');
  const open = report.jobs.some((j) => j.open);
  return (
    <Section title="Let Ultron manage it" note="He plans it with your main coding partner, tests each step and reports. Nothing goes into your project until you merge it.">
      {!open && (
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void act(async () => { await call(`projects/${report.project.id}/manage`, { goal }); setGoal(''); }); }}>
          <input
            aria-label="Goal" value={goal} onChange={(e) => setGoal(e.target.value)} maxLength={2000}
            placeholder={report.project.objective || 'The goal. Empty: fix what matters most'} className="rounded-lg px-3 py-1.5 text-sm flex-1 min-w-0" style={field}
          />
          <button type="submit" disabled={busy} className="px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer disabled:opacity-50" style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)' }}>Start</button>
        </form>
      )}
      {report.jobs.map((j) => <JobCard key={j.id} job={j} act={act} busy={busy} />)}
    </Section>
  );
}

function Talk({ projectId, act, busy }: { projectId: string; act: Act; busy: boolean }) {
  const [talk, setTalk] = useState<Conversation | null>(null);
  return (
    <Section title="Your conversation with Claude" note="From Claude Code on this PC. It is shown here only, and never sent to an AI.">
      <div>
        <Button disabled={busy} onClick={() => (talk ? setTalk(null) : void act(async () => setTalk(await call<Conversation>(`projects/${projectId}/conversation`))))}>
          {talk ? 'Hide it' : 'Show the conversation'}
        </Button>
      </div>
      {talk?.said.length === 0 && <p>There is none in this folder. Chats on claude.ai aren’t kept on this PC.</p>}
      {talk && talk.said.length > 0 && (
        <div className="flex flex-col gap-2 max-h-96 overflow-auto" tabIndex={0} role="region" aria-label="Conversation">
          {talk.said.map((s, i) => (
            <p key={i} className="text-xs whitespace-pre-wrap break-words"><b style={{ color: 'var(--color-text)' }}>{s.who === 'you' ? 'You' : 'Claude'}</b> ({ago(s.ts)}) {s.text}</p>
          ))}
        </div>
      )}
    </Section>
  );
}

export function GitHubNews({ found }: { found: NonNullable<Report['github']> }) {
  const open = found.pulls.filter((p) => p.state === 'open');
  const checks: Record<string, string> = { passed: 'checks passed', failed: 'checks failed', running: 'checks running' };
  return (
    <Section title="On GitHub" note={found.ts ? `Looked ${ago(found.ts)}.` : undefined}>
      {found.why && <p>{found.why}</p>}
      {open.map((p) => (
        <p key={p.number} className="break-words">
          {p.url.startsWith('https://github.com/') ? <a href={p.url} target="_blank" rel="noreferrer" className="underline">{p.number} {p.title}</a> : `${p.number} ${p.title}`}
          {' '}({[p.claude ? 'made with Claude' : `from ${p.author}`, p.outside && 'not one of your branches', p.draft && 'draft', checks[p.checks ?? '']].filter(Boolean).join(', ')})
        </p>
      ))}
      {!open.length && found.ts > 0 && !found.why && <p>No open pull request.</p>}
    </Section>
  );
}

const THERE: Record<string, string> = {
  working: 'In progress', needs_you: 'Waiting for you', review: 'Ready for you to look at', done: 'Done', failed: 'Failed', paused: 'Paused',
};

export function OnClaude({ found, act, busy }: { found: Elsewhere; act: Act; busy: boolean }) {
  const [repo, setRepo] = useState('');
  const save = (body: { repo: string; aloud: boolean }) => void act(() => call('elsewhere', body));
  if (!found.repo || !found.note) {
    return (
      <Section title="On claude.ai" note="Claude can keep a short status note about your work there, in a private GitHub repository.">
        <div className="flex flex-wrap items-center gap-2">
          <input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="owner/name" aria-label="Repository of the status note" className="rounded-lg px-3 py-1.5 text-sm" style={field} />
          <Button onClick={() => save({ repo, aloud: false })} disabled={busy || !repo.trim()}>Follow this note</Button>
        </div>
      </Section>
    );
  }
  const { note } = found;
  return (
    <Section title="On claude.ai" note={note.written ? `Claude's note is from ${ago(note.written)}.` : 'No note yet.'}>
      {note.why && <p>{note.why}</p>}
      {note.projects.map((p) => (
        <div key={p.name} className="flex flex-col gap-1">
          <b style={{ color: 'var(--color-text)' }}>{p.name}</b>
          {p.jobs.map((j) => (
            <p key={j.title} className="break-words">{j.title}: {THERE[j.state] ?? 'Open'}.{j.now && ` ${j.now}`}{j.needs && <b> Needs you: {j.needs}</b>}</p>
          ))}
        </div>
      ))}
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={found.aloud} disabled={busy} onChange={(e) => save({ repo: found.repo, aloud: e.target.checked })} />
        Ultron may talk about it (its text then reaches his AI model and voice)
      </label>
      <div><Button onClick={() => save({ repo: '', aloud: false })} disabled={busy}>Stop following</Button></div>
    </Section>
  );
}

function RunRow({ run, act, busy }: { run: Run; act: Act; busy: boolean }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="min-w-0 break-words">{run.command} (process {run.pid ?? 'starting'}, since {ago(run.started ?? run.created)})</span>
      <Button disabled={busy} onClick={() => void act(() => call(`runs/${run.id}/stop`, {}))}>Stop</Button>
    </div>
  );
}

export function Detail({ report, agents, partner = 'opencode', act, busy, onBack }: { report: Report; agents: Agent[]; partner?: string; act: Act; busy: boolean; onBack: () => void }) {
  const [log, setLog] = useState<Run | null>(null);
  const [note, setNote] = useState('');
  const { project, repository: repo } = report;
  const kinds = ['test', 'build', 'lint', 'dev'].filter((k) => project.commands[k]);
  const labels: Record<string, string> = { test: 'Run tests', build: 'Build', lint: 'Check code', dev: 'Start app' };
  const ran = report.processes.filter((p) => p.ports.length > 0);
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div className="min-w-0">
          <button type="button" onClick={onBack} className="text-xs inline-flex items-center gap-1 cursor-pointer mb-1" style={dim}><ArrowLeft size={12} /> All projects</button>
          <h1 className="text-lg font-semibold flex items-center gap-3" style={{ color: 'var(--color-text)' }}>{project.name} <Badge state={report.state} /></h1>
          <p className="text-xs break-all" style={{ color: 'var(--color-text-tertiary)' }}>{project.path}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {kinds.map((k) => (
            <Button key={k} disabled={busy} onClick={() => void act(() => call(`projects/${project.id}/run`, { kind: k }))}><Play size={12} /> {labels[k]}</Button>
          ))}
        </div>
      </div>
      {report.blockers.length > 0 && (
        <div className="rounded-xl p-4 mb-4 text-sm" style={{ ...box, borderColor: 'var(--color-warning)', color: 'var(--color-text)' }}>
          <b>In the way</b>
          <ul className="list-disc pl-5 mt-1">{report.blockers.map((b, i) => <li key={i} className="break-words">{b}</li>)}</ul>
        </div>
      )}
      <div className="mb-4"><Repair report={report} act={act} busy={busy} /></div>
      <div className="mb-4"><Manage key={project.id} report={report} act={act} busy={busy} /></div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Checked by Ultron" note="Tests and builds Ultron ran itself, and whether they still fit the code.">
          {(['test', 'build', 'lint'] as const).filter((k) => project.commands[k] || report.checks[k]).map((k) => {
            const run = report.checks[k];
            return (
              <div key={k} className="flex items-center justify-between gap-3">
                <span>{{ test: 'Tests', build: 'Build', lint: 'Code check' }[k]}: {checkText(run)}</span>
                {run && <Button onClick={() => void act(async () => setLog(await call<Run>(`runs/${run.id}`)))}>Output</Button>}
              </div>
            );
          })}
          {!project.commands.test && <p>I found no test command in this project.</p>}
          {log && <pre className="text-xs whitespace-pre-wrap break-words rounded-lg p-3 max-h-72 overflow-auto" style={{ background: 'var(--color-code-bg)' }}>{log.log || 'No output.'}</pre>}
        </Section>
        <Section title="In the repository" note="What the files and Git show now.">
          {repo.git ? (
            <>
              <p><GitBranch size={12} className="inline mr-1" />{repo.branch || 'No branch'}, {repo.changed_count ? `${repo.changed_count} uncommitted file${repo.changed_count === 1 ? '' : 's'}` : 'nothing uncommitted'}{repo.not_pushed ? `, ${repo.not_pushed} not pushed` : ''}</p>
              {repo.commits?.map((c) => <p key={c.id} className="text-xs break-words">{c.id} {c.text} ({c.author}, {ago(c.ts)})</p>)}
            </>
          ) : <p>This project isn’t in Git, so there is no history to look at.</p>}
        </Section>
        <Section title="Running now" note="Processes that are alive at this moment.">
          {report.runs.map((r) => <RunRow key={r.id} run={r} act={act} busy={busy} />)}
          {ran.map((p) => <p key={p.pid}>{p.name} on port {p.ports.join(', ')} (process {p.pid})</p>)}
          {report.runs.length + ran.length === 0 && <p>Nothing of this project is running.</p>}
          {report.claude && (
            <p className="text-xs">
              {report.claude.live.length > 0
                ? `Claude Code has ${report.claude.live.length} session(s) open here. That doesn’t say how far the work is.`
                : report.claude.asked ? 'Claude Code has no session open here.' : `Claude’s sessions can’t be read: ${report.claude.why}`}
              {report.claude.last_seen && ` Its last conversation here was written ${ago(report.claude.last_seen.ts)}.`}
            </p>
          )}
        </Section>
        <Section title="Give an agent a task" note="Ultron tracks it, checks the result and tells you.">
          <NewTask report={report} agents={agents} partner={partner} act={act} busy={busy} />
        </Section>
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Section title="Agent tasks" note="The state is Ultron’s own finding. What an agent claims is shown apart.">
          {report.tasks.length === 0 && <p>No agent has worked here yet.</p>}
          {report.tasks.map((t) => <TaskCard key={t.id} task={t} act={act} busy={busy} />)}
        </Section>
        <div className="flex flex-col gap-4 min-w-0">
          {report.github && <GitHubNews found={report.github} />}
          <Talk key={project.id} projectId={project.id} act={act} busy={busy} />
          <Section title="Remembered">
            {report.facts.map((f) => (
              <div key={f.id} className="flex items-start justify-between gap-3">
                <span className="min-w-0 break-words"><b>{f.kind}</b> {f.text}</span>
                <Button onClick={() => void act(() => call(`facts/${f.id}`, undefined, 'DELETE'))}>Forget</Button>
              </div>
            ))}
            <form
              className="flex gap-2"
              onSubmit={(e) => { e.preventDefault(); void act(async () => { await call(`projects/${project.id}/facts`, { text: note }); setNote(''); }); }}
            >
              <input aria-label="Something to remember" value={note} onChange={(e) => setNote(e.target.value)} placeholder="A decision, a problem, a goal" className="rounded-lg px-3 py-1.5 text-sm flex-1 min-w-0" style={field} />
              <Button disabled={!note.trim()} onClick={() => void act(async () => { await call(`projects/${project.id}/facts`, { text: note }); setNote(''); })}>Remember</Button>
            </form>
          </Section>
          <Section title="Activity">
            {report.activity.length === 0 && <p>Nothing yet.</p>}
            {report.activity.slice(0, 20).map((a) => (
              <p key={a.id} className="text-xs break-words"><b>{{ agent: 'Agent says', repository: 'Repository', process: 'Process', check: 'Checked', user: 'You' }[a.source] ?? a.source}</b> {a.text} ({ago(a.ts)})</p>
            ))}
          </Section>
        </div>
      </div>
    </>
  );
}

function Settings({ act, busy }: { act: Act; busy: boolean }) {
  const [perms, setPerms] = useState<Permissions | null>(null);
  const [notes, setNotes] = useState<Notifications | null>(null);
  useEffect(() => {
    void act(async () => {
      setPerms(await call<Permissions>('permissions'));
      setNotes(await call<Notifications>('notifications'));
    });
  }, [act]);
  const change = (body: unknown) => act(async () => {
    const { settings } = await call<{ settings: Notifications['settings'] }>('notifications', body);
    setNotes((n) => n && { ...n, settings });
  });
  const names: Record<string, string> = { allow: 'Allow', ask: 'Ask me first', deny: 'Off' };
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Section title="What Ultron may do" note="More rights can only be given on the PC itself. Off works from anywhere.">
        {perms?.broken && <p style={{ color: 'var(--color-warning)' }}>The settings file couldn’t be read, so Ultron asks for everything.</p>}
        {perms?.permissions.map((p) => (
          <label key={p.name} className="flex items-center justify-between gap-3">
            <span className="min-w-0"><span style={{ color: 'var(--color-text)' }}>{p.title}</span><br /><span className="text-xs">{p.about}</span></span>
            <select
              value={p.mode} disabled={busy} className="rounded-lg px-2 py-1 text-xs shrink-0" style={field}
              onChange={(e) => void act(async () => setPerms(await call<Permissions>('permissions', { name: p.name, mode: e.target.value })))}
            >
              {p.choices.map((c) => <option key={c} value={c}>{names[c]}</option>)}
            </select>
          </label>
        ))}
      </Section>
      <div className="flex flex-col gap-4 min-w-0">
        <Section title="Folders Ultron may work in">
          {perms?.folders.length === 0 && <p>None yet.</p>}
          {perms?.folders.map((f) => (
            <div key={f} className="flex items-center justify-between gap-3">
              <span className="break-all">{f}</span>
              <Button disabled={busy} onClick={() => void act(async () => setPerms(await call<Permissions>('folders', { folder: f, approve: false })))}>Take back</Button>
            </div>
          ))}
        </Section>
        {notes && (
          <Section title="Tell me about">
            {Object.entries(notes.kinds).map(([k, label]) => (
              <label key={k} className="flex gap-2 items-center"><input type="checkbox" checked={notes.settings.kinds[k]} onChange={(e) => void change({ kinds: { [k]: e.target.checked } })} /> {label}</label>
            ))}
            <b className="mt-2" style={{ color: 'var(--color-text)' }}>Where</b>
            {Object.entries(notes.channels).map(([k, label]) => (
              <label key={k} className="flex gap-2 items-center"><input type="checkbox" checked={notes.settings.channels[k]} onChange={(e) => void change({ channels: { [k]: e.target.checked } })} /> {label}</label>
            ))}
            <label className="flex gap-2 items-center">
              <input type="checkbox" checked={notes.settings.quiet !== null} onChange={(e) => void change({ quiet: e.target.checked ? [22, 7] : null })} />
              Quiet from {notes.settings.quiet?.[0] ?? 22}:00 to {notes.settings.quiet?.[1] ?? 7}:00
            </label>
          </Section>
        )}
      </div>
    </div>
  );
}

function AddFolder({ data, act, busy }: { data: Overview; act: Act; busy: boolean }) {
  const [folder, setFolder] = useState('');
  const approve = () => void act(async () => { await call('folders', { folder }); setFolder(''); });
  return (
    <Section title={data.projects.length ? 'Add projects' : 'Where are your projects?'} note="Ultron only works in folders you approve. It can then read and change files there, and run the projects’ own tests and builds.">
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); approve(); }}>
        <input aria-label="Folder" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="Full path, such as D:\Projects" className="rounded-lg px-3 py-1.5 text-sm flex-1 min-w-0" style={field} />
        <Button tone="main" disabled={busy || !folder.trim()} onClick={approve}><FolderPlus size={12} /> Approve folder</Button>
      </form>
      {data.found.map((f) => (
        <div key={f} className="flex items-center justify-between gap-3">
          <span className="break-all">{f}</span>
          <Button disabled={busy} onClick={() => void act(() => call('projects', { folder: f }))}>Add</Button>
        </div>
      ))}
    </Section>
  );
}

export function ProjectsPage() {
  const [data, setData] = useState<Overview | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [openId, setOpenId] = useState('');
  const [partners, setPartners] = useState<Partners | null>(null);
  const agents = partners?.agents ?? [];
  const ask = useCallback(async () => setPartners(await call<Partners>('agents-ready')), []);
  const [settings, setSettings] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const [all, one] = await Promise.all([
      call<Overview>('projects'),
      openId ? call<Report>(`projects/${openId}`) : null,
    ]);
    setData(all);
    setReport(one);
  }, [openId]);

  const act: Act = useCallback(async (work) => {
    setBusy(true);
    setError('');
    try {
      await work();
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [load]);

  useEffect(() => {
    let live = true;
    const tick = () => {
      if (!document.hidden) load().catch((e: Error) => live && setError(e.message));
    };
    tick();
    const timer = setInterval(tick, 5000);
    return () => { live = false; clearInterval(timer); };
  }, [load]);
  useEffect(() => { ask().catch(() => {}); }, [ask]);

  const shown = report && report.project.id === openId ? report : null;
  return (
    <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-10">
      <div className="max-w-6xl mx-auto w-full">
        <div className="flex flex-wrap items-center justify-end gap-2 mb-4">
          <Button onClick={() => void act(async () => {})} disabled={busy}><RefreshCw size={12} /> Refresh</Button>
          <Button onClick={() => setSettings(!settings)}>{settings ? 'Back to projects' : 'Permissions and alerts'}</Button>
          {data?.stopped
            ? <Button tone="main" disabled={busy} onClick={() => void act(() => call('emergency-stop/release', {}))}>Let Ultron work again</Button>
            : <Button tone="danger" onClick={() => void act(() => call('emergency-stop', {}))}><CircleStop size={12} /> Stop everything</Button>}
        </div>
        {error && <p role="alert" className="rounded-xl p-3 mb-4 text-sm" style={{ ...box, borderColor: 'var(--color-error)', color: 'var(--color-error)' }}>{error}</p>}
        {data?.stopped && <p role="status" className="rounded-xl p-3 mb-4 text-sm" style={{ ...box, borderColor: 'var(--color-warning)', color: 'var(--color-text)' }}>Everything is stopped. No agent, command or automation runs until you let it.</p>}
        {settings ? <Settings act={act} busy={busy} />
          : openId ? (shown
            ? <Detail report={shown} agents={agents} partner={partners?.partner} act={act} busy={busy} onBack={() => setOpenId('')} />
            : <p className="text-sm" style={dim}>Looking at the project…</p>)
          : data ? (
            <>
              <h1 className="text-lg font-semibold mb-4" style={{ color: 'var(--color-text)' }}>Projects</h1>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 mb-4">
                {data.projects.map((p) => <ProjectCard key={p.id} card={p} onOpen={() => setOpenId(p.id)} />)}
              </div>
              <div className="grid gap-4 lg:grid-cols-2">
                {data.elsewhere && <OnClaude found={data.elsewhere} act={act} busy={busy} />}
                <AddFolder data={data} act={act} busy={busy} />
                {partners && <Partner now={partners} act={act} busy={busy} onChange={ask} />}
                <Section title="Agents">
                  {agents.length === 0 && <p>Asking them…</p>}
                  {agents.map((a) => <p key={a.agent}><b style={{ color: 'var(--color-text)' }}>{a.name}</b> {a.version} {a.ready ? 'is ready.' : a.why}</p>)}
                </Section>
                <Section title="Running now">
                  {data.runs.map((r) => <RunRow key={r.id} run={r} act={act} busy={busy} />)}
                  {data.tasks.filter((t) => t.state === 'Running').map((t) => (
                    <div key={t.id} className="flex flex-col gap-2 min-w-0"><p className="break-words">{t.agent}: {t.title}</p><TaskChat task={t} /></div>
                  ))}
                  {data.runs.length + data.tasks.filter((t) => t.state === 'Running').length === 0 && <p>Nothing.</p>}
                </Section>
                <Section title="Latest news">
                  {data.alerts.length === 0 && <p>Nothing yet.</p>}
                  {data.alerts.slice(0, 8).map((a) => <p key={a.id} className="break-words"><b style={{ color: 'var(--color-text)' }}>{a.title}</b> {a.text} ({ago(a.ts)})</p>)}
                </Section>
              </div>
            </>
          ) : !error && <p className="text-sm" style={dim}>Loading your projects…</p>}
      </div>
    </div>
  );
}
