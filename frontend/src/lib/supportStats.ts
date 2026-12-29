import { authHeaders } from './api';
import { fetchHistory, hub, isSynced } from './phone';

/** "Your month with Ultron", counted from its own log and chat (nothing leaves the PC or phone). */
export type Bill = { rows: [string, string][]; total: number };

const MOST = 500; // the newest lines each route returns; above that the bill says "500+"
const KINDS: [string, RegExp][] = [
  ['Clicks and typing', /^desktop_|^browser_(click|type)/],
  ['Apps and pages opened', /^(open_app|open_website|browser_open)$/],
  ['Web searches', /^web_search$/],
];

export function makeBill(actions: { ts: number; tool: string }[], chat: { ts: number; role: string }[], nowMs = Date.now()): Bill {
  const since = nowMs / 1000 - 30 * 86400;
  const done = actions.filter((a) => a.ts >= since);
  const answers = chat.filter((c) => c.ts >= since && c.role === 'ultron').length;
  const count = (n: number, capped: boolean) => (capped ? `${n}+` : `${n}`);
  const all = done.length >= MOST;
  // No line of nothing: a phone without a PC keeps no history to count.
  const rows: [string, string][] = answers ? [['Questions answered', count(answers, chat.length >= MOST)]] : [];
  let other = done.length;
  for (const [name, tool] of KINDS) {
    const n = done.filter((a) => tool.test(a.tool)).length;
    other -= n;
    if (n) rows.push([name, count(n, all)]);
  }
  if (other) rows.push(['Other jobs done', count(other, all)]);
  return { rows, total: answers + done.length };
}

export async function loadBill(): Promise<Bill> {
  const [actions, chat] = await Promise.all([
    isSynced()
      ? fetch(`${hub()}/v1/ultron/actions?limit=${MOST}`, { headers: authHeaders() })
          .then((r) => (r.ok ? r.json() : { actions: [] }))
          .then((d) => d.actions ?? [])
          .catch(() => [])
      : [],
    fetchHistory(MOST),
  ]);
  return makeBill(actions, chat);
}

const SHOWN = 'ultron.bill';
/** It shows itself every two weeks at most, and only once Ultron has been useful. */
export const billDue = (bill: Bill, nowMs = Date.now()): boolean => bill.total >= 10 && nowMs - Number(localStorage.getItem(SHOWN) ?? 0) > 14 * 86400_000;
export const billShown = (nowMs = Date.now()): void => localStorage.setItem(SHOWN, String(nowMs));
