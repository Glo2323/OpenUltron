import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { ago, call, checkText, type Card, type Run, type Task } from '../lib/projects';
import { ProjectCard, TaskCard } from './ProjectsPage';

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
