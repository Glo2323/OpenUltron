import { apiFetch } from './api';

export type State =
  | 'Not started' | 'Queued' | 'Running' | 'Blocked' | 'Completed' | 'Verified' | 'Failed' | 'Unknown' | 'Cancelled';

export interface Finding { file: string; line: number | null; severity: string; problem: string; fix: string; located?: boolean }

export interface Task {
  id: string; project_id: string; agent: string; kind: 'review' | 'build'; title: string; state: State; why: string;
  created: number; updated: number; branch: string; session: string; attempts: number; agent_said: string;
  checks: { check: string; passed: boolean; output: string }[];
  files: string[]; changes: string; summary: string; findings: Finding[];
  merged: string; dropped: boolean; next_agent: string; can_merge: boolean;
}

export interface Run {
  id: string; project_id: string; kind: string; state: string; pid: number | null; returncode: number | null;
  command: string; note: string; created: number; started: number | null; ended: number | null; log?: string; current?: boolean;
}

export interface Card {
  id: string; name: string; path: string; languages: string[]; frameworks: string[]; objective: string;
  last_activity: number; branch: string; missing: boolean; state: State; open_tasks: number; done_tasks: number;
  failed_tasks: number; running: number; test: Run | null;
}

/** The agents, and which one gets the user's projects. */
export interface Partners { agents: Agent[]; partner: string; model: string; models: string[] }

/** One goal Ultron works on by himself, step by step. */
export interface Job {
  id: string; project_id: string; goal: string; state: 'Planning' | 'Working' | 'Checking' | 'Done' | 'Stuck' | 'Stopped';
  open: boolean; at: number; steps: { title: string; state: 'waiting' | 'done' | 'failed'; tries: number; tested: boolean }[];
  why: string; files: string[]; judgement: string; grade: string; comment: string; created: number; updated: number;
  merged: boolean; merge_task: string; say: string; agent?: string;
}

/** One goal Ultron sees through: check, repair, check again. */
export interface Assignment {
  id: string; objective: string; state: 'Working' | 'Waiting' | 'Blocked' | 'Done' | 'Stopped'; open: boolean; say: string;
  created: number; updated: number; history: { ts: number; state: string; text: string; code: number | null }[];
}

export interface Pull {
  number: number; title: string; author: string; claude: boolean; outside: boolean; state: string; draft: boolean;
  url: string; merged: number | null; checks?: string;
}

export interface Conversation { id: string; count: number; said: { who: 'you' | 'claude'; text: string; ts: number | null }[] }

/** What Ultron and an agent say to each other about one task. */
export interface Chat {
  agent: string; whole: boolean; left_out: boolean;
  said: { who: 'ultron' | 'agent' | 'step'; text: string; ts: number | null }[];
}

export const GRADES = ['A+', 'A', 'A-', 'B+', 'B', 'B-', 'C+', 'C', 'C-', 'D+', 'D', 'D-', 'F'];

export interface Alert { id: number; kind: string; title: string; text: string; ts: number; seen: number }

export interface Overview {
  projects: Card[]; tasks: Task[]; runs: Run[]; folders: string[]; found: string[];
  stopped: { at: number; why: string } | null; alerts: Alert[]; elsewhere?: Elsewhere;
}

/** The status note Claude keeps about the work on claude.ai. */
export interface Elsewhere {
  repo: string; aloud: boolean;
  note: {
    written: number; why: string;
    projects: { name: string; jobs: { title: string; state: string; now: string; needs: string; updated: number }[] }[];
  } | null;
}

export interface Report {
  project: { id: string; name: string; path: string; commands: Record<string, string[]>; languages: string[]; frameworks: string[]; tools: string[]; objective: string };
  missing: boolean; state: State; tasks: Task[]; runs: Run[]; blockers: string[]; say: string;
  repository: {
    git: boolean; branch?: string; head?: string; changed?: string[]; changed_count?: number; not_pushed?: number | null;
    commits?: { id: string; author: string; ts: number; text: string }[];
  };
  processes: { pid: number; name: string; started: number; ports: number[] }[];
  checks: Record<string, Run | null>;
  claude: { asked: boolean; live: { id: string; name: string; status: string }[]; last_seen: { ts: number } | null; why: string } | null;
  jobs: Job[]; assignments: Assignment[]; github: { repo: string; ts: number; pulls: Pull[]; why: string } | null;
  facts: { id: number; kind: string; text: string }[];
  activity: { id: number; source: string; kind: string; text: string; ts: number }[];
}

export interface Agent { agent: string; name: string; version: string; ready: boolean; why: string }

export interface Permissions {
  permissions: { name: string; title: string; about: string; mode: string; choices: string[] }[];
  folders: string[]; stopped: { at: number; why: string } | null; broken: boolean;
}

export interface Notifications {
  settings: { kinds: Record<string, boolean>; channels: Record<string, boolean>; quiet: [number, number] | null };
  kinds: Record<string, string>; channels: Record<string, string>;
}

/** What the server refuses, in its own words. `status` tells a question (409) from a refusal. */
export class ProjectError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

export async function call<T>(path: string, body?: unknown, method = body === undefined ? 'GET' : 'POST'): Promise<T> {
  const res = await apiFetch(`/v1/ultron/${path}`, {
    method,
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
  if (res.ok) return res.json() as Promise<T>;
  const detail: unknown = await res.json().then((d: { detail?: unknown }) => d.detail).catch(() => null);
  throw new ProjectError(typeof detail === 'string' ? detail : `Ultron answered ${res.status}.`, res.status);
}

export function ago(ts: number | null | undefined, now = Date.now() / 1000): string {
  if (!ts) return 'never';
  const s = Math.max(0, now - ts);
  for (const [size, name] of [[86400, 'day'], [3600, 'hour'], [60, 'minute']] as const) {
    if (s >= size) {
      const n = Math.floor(s / size);
      return `${n} ${name}${n === 1 ? '' : 's'} ago`;
    }
  }
  return 'just now';
}

/** What a check proves about the code as it is now. Old results prove nothing. */
export function checkText(run: Run | null | undefined): string {
  if (!run) return 'Not run yet';
  const words: Record<string, string> = { passed: 'Passed', failed: 'Failed', timed_out: 'Took too long', stopped: 'Stopped', lost: 'Outcome unknown' };
  const result = `${words[run.state] ?? run.state} ${ago(run.ended)}`;
  return run.current ? result : `${result}, but the code has changed since`;
}
