import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { ago, call, checkText, type Card, type Job, type Run, type Task } from '../lib/projects';
import { AssignmentCard, ChatLines, GitHubNews, JobCard, OnClaude, Partner, ProjectCard, TaskCard } from './ProjectsPage';

const fetched = vi.hoisted(() => vi.fn());
vi.mock('../lib/api', () => ({ apiFetch: fetched }));

const run: Run = {
  id: 'r', project_id: 'p', kind: 'test', state: 'passed', pid: 1, returncode: 0, command: 'pytest', note: '',
  created: 0, started: 0, ended: Date.now() / 1000, current: true,
};
const task: Task = {
  id: 'd', project_id: 'p', agent: 'Claude', kind: 'build', title: 'Add mul', state: 'Verified', why: 'The tests passed on this work.',
  created: 0, updated: 0, branch: 'ultron/add-mul', session: '', attempts: 1, agent_said: 'All perfect!',
  checks: [{ check: 'tests', passed: true, output: '' }], files: ['calc.py'], changes: '', summary: '', findings: [],
  merged: '', dropped: false, next_agent: '', can_merge: true,
};
const show = (t: Partial<Task>) => renderToStaticMarkup(<TaskCard task={{ ...task, ...t }} act={vi.fn()} busy={false} />);

describe('Projects page', () => {
  it('never shows an old test result as proof for the code of now', () => {
    expect(checkText(null)).toBe('Not run yet');
    expect(checkText(run)).toBe('Passed just now');
    expect(checkText({ ...run, current: false })).toContain('the code has changed since');
    expect(checkText({ ...run, state: 'lost' })).toContain('Outcome unknown');
  });

  it('shows who said what in the chat of a task', () => {
    const said = [
      { who: 'ultron' as const, text: 'Add mul', ts: null }, { who: 'step' as const, text: 'Reads calc.py', ts: null },
      { who: 'agent' as const, text: 'Done.', ts: null },
    ];
    const html = renderToStaticMarkup(<ChatLines chat={{ agent: 'Claude', whole: true, left_out: false, said }} />);
    expect(html.replace(/<[^>]+>/g, '|')).toMatch(/Ultron.*Add mul.*Reads calc\.py.*Claude.*Done\./);
    expect(html).not.toContain('Only the request');
    expect(renderToStaticMarkup(<ChatLines chat={{ agent: 'The local model', whole: false, left_out: false, said }} />)).toContain('The local model keeps no chat');
    expect(show({})).toContain('Show the chat with Claude');
  });

  it('shows who the main coding partner is', () => {
    const agent = (a: string, name: string, ready: boolean) => ({ agent: a, name, installed: ready, ready, version: '1', why: ready ? '' : 'It isn’t installed.', permission: 'allow' });
    const now = { agents: [agent('opencode', 'OpenCode', false), agent('claude', 'Claude', true)], partner: 'opencode', model: 'p/good', models: ['p/good'] };
    const html = (more = {}) => renderToStaticMarkup(<Partner now={{ ...now, ...more }} act={vi.fn()} busy={false} onChange={vi.fn()} />);
    expect(html()).toMatch(/aria-checked="true"[^>]*>OpenCode/);
    expect(html()).toContain('Until then the other one stands in');
    expect(html()).toContain('p/good');
    expect(html({ partner: 'claude' })).toMatch(/aria-checked="true"[^>]*>Claude/);
    expect(html({ partner: 'claude' })).not.toContain('p/good');
  });

  it('keeps the agent’s words apart from what was checked', () => {
    const html = show({});
    expect(html).toContain('Checked by Ultron: tests passed');
    expect(html).toContain('What Claude says (not checked)');
    expect(html).toContain('not in your project yet');
    expect(html).toContain('Merge into my project');
  });

  it('offers to go on only when it is stuck, and to cancel only while it is open', () => {
    expect(show({})).not.toContain('Cancel');
    const stuck = show({ state: 'Unknown', can_merge: false });
    expect(stuck).toContain('Go on');
    expect(stuck).toContain('Cancel');
    expect(stuck).not.toContain('Delete its copy');
  });

  it('marks a finding that points at nothing', () => {
    const html = show({ findings: [{ file: 'x.py', line: 1, severity: 'high', problem: 'p', fix: '', located: false }] });
    expect(html).toContain('that place doesn’t exist');
  });

  it('shows the note from claude.ai with what waits for the user', () => {
    const note = {
      written: Date.now() / 1000, why: '',
      projects: [{ name: 'OpenUltron', jobs: [{ title: 'Fix it', state: 'needs_you', now: 'Built.', needs: 'Merge it.', updated: 0 }] }],
    };
    const html = renderToStaticMarkup(<OnClaude found={{ repo: 'me/status', aloud: true, note }} act={vi.fn()} busy={false} />);
    expect(html).toContain('Fix it: Waiting for you. Built.');
    expect(html).toContain('Needs you: Merge it.');
    expect(renderToStaticMarkup(<OnClaude found={{ repo: '', aloud: false, note: null }} act={vi.fn()} busy={false} />)).toContain('Follow this note');
  });

  it('asks for a grade when a job has ended, and not before', () => {
    const job: Job = {
      id: 'm', project_id: 'p', goal: 'Multiply', state: 'Done', open: false, at: 1, why: '', files: ['calc.py'], judgement: '',
      steps: [{ title: 'Add mul', state: 'done', tries: 1, tested: true }], grade: '', comment: '', created: 0, updated: 0,
      merged: false, merge_task: 'd', say: 'calc: done.',
    };
    const showJob = (j: Partial<Job>) => renderToStaticMarkup(<JobCard job={{ ...job, ...j }} act={vi.fn()} busy={false} />);
    expect(showJob({})).toContain('Give grade');
    expect(showJob({})).toContain('Merge into my project');
    expect(showJob({})).toContain('(tests passed)');
    const open = showJob({ state: 'Working', open: true, merge_task: '' });
    expect(open).toContain('Stop');
    expect(open).not.toContain('Give grade');
    expect(open).not.toContain('Merge');
  });

  it('shows what a task did, and asks the user only when it needs them', () => {
    const task = {
      id: 'a', objective: 'Find the error and fix it', state: 'Blocked' as const, open: false, say: 'The tests still fail.', created: 0, updated: 0,
      history: [{ ts: 1, state: 'failed', text: 'The tests failed', code: 1 }],
    };
    const html = renderToStaticMarkup(<AssignmentCard task={task} act={vi.fn()} busy={false} />);
    expect(html).toContain('Needs you');
    expect(html).toContain('Go on now');
    expect(html).toContain('The tests failed');
    expect(html).not.toContain('Stop');
  });

  it('links only to GitHub, and marks a stranger’s pull request', () => {
    const pull = { number: 7, title: 'Hi', author: 'x', claude: false, outside: true, state: 'open', draft: false, url: 'javascript:alert(1)', merged: null };
    const html = renderToStaticMarkup(<GitHubNews found={{ repo: 'me/calc', ts: 1, pulls: [pull], why: '' }} />);
    expect(html).not.toContain('href');
    expect(html).toContain('not one of your branches');
  });

  it('says when a project’s folder is gone', () => {
    const card: Card = {
      id: 'p', name: 'Calc', path: '/x', languages: [], frameworks: [], objective: '', last_activity: 0, branch: '', missing: true,
      state: 'Unknown', open_tasks: 0, done_tasks: 0, failed_tasks: 0, running: 0, test: null,
    };
    expect(renderToStaticMarkup(<ProjectCard card={card} onOpen={vi.fn()} />)).toContain('Its folder is gone.');
  });

  it('passes on what the server refuses, in its words', async () => {
    fetched.mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'Switched off.' }), { status: 403 }));
    await expect(call('tasks', {})).rejects.toMatchObject({ message: 'Switched off.', status: 403 });
    expect(ago(0)).toBe('never');
    expect(ago(100, 7300)).toBe('2 hours ago');
  });
});
