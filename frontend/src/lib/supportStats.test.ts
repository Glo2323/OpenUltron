import { describe, expect, it, vi } from 'vitest';
import { billDue, billShown, makeBill } from './supportStats';

const now = Date.UTC(2026, 11, 16, 12);
const t = now / 1000;
const day = 86400;
const did = (tool: string, ts = t) => ({ tool, ts });

describe('the bill', () => {
  it('counts the last 30 days by kind, and only your answers', () => {
    const actions = [did('open_app'), did('open_website'), did('desktop_click'), did('web_search'), did('get_weather'), did('open_app', t - 40 * day)];
    const chat = [{ ts: t, role: 'user' }, { ts: t, role: 'ultron' }, { ts: t - 31 * day, role: 'ultron' }];
    expect(makeBill(actions, chat, now)).toEqual({
      rows: [['Questions answered', '1'], ['Clicks and typing', '1'], ['Apps and pages opened', '2'], ['Web searches', '1'], ['Other jobs done', '1']],
      total: 6,
    });
  });
  it('has no line of zero when nothing was counted (a phone without a PC)', () => {
    expect(makeBill([], [], now)).toEqual({ rows: [], total: 0 });
  });
  it('says "+" when the log holds more than it returns', () => {
    expect(makeBill(Array(500).fill(did('desktop_keys')), [], now).rows).toContainEqual(['Clicks and typing', '500+']);
  });
  it('shows itself only to someone it helped, every two weeks at most', () => {
    const kept = new Map<string, string>();
    vi.stubGlobal('localStorage', { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => kept.set(k, v) });
    const some = makeBill([], Array(10).fill({ ts: t, role: 'ultron' }), now);
    expect(billDue(makeBill([], [], now), now)).toBe(false);
    expect(billDue(some, now)).toBe(true);
    billShown(now);
    expect(billDue(some, now + 13 * day * 1000)).toBe(false);
    expect(billDue(some, now + 15 * day * 1000)).toBe(true);
  });
});
