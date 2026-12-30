import { afterEach, expect, it, vi } from 'vitest';
import { checkLink, fetchHistory } from './phone';

afterEach(() => vi.unstubAllGlobals());

it('shows no history when the server answers something else (#339)', async () => {
  vi.stubGlobal('window', {});
  vi.stubGlobal('localStorage', { getItem: () => null });
  vi.stubGlobal('fetch', async () => ({ ok: true, json: async () => ({}) }));
  expect(await fetchHistory()).toEqual([]);
});

it('uploads a long queue in parts the PC accepts, and keeps what failed', async () => {
  const line = (i: number) => ({ id: `q${i}`, ts: i, role: 'user', text: String(i) });
  const kept = new Map([['ultron.phone', JSON.stringify({ key: 'k' })], ['ultron.phone.queue', JSON.stringify(Array.from({ length: 450 }, (_, i) => line(i)))]]);
  const sizes: number[] = [];
  vi.stubGlobal('window', { location: { hash: '' } });
  vi.stubGlobal('navigator', { userAgent: 'iPhone', maxTouchPoints: 5 });
  vi.stubGlobal('localStorage', { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => kept.set(k, v), removeItem: (k: string) => kept.delete(k) });
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') sizes.push(JSON.parse(String(init.body)).entries.length);
    return { ok: !(url.endsWith('/history') && sizes.length === 3), json: async () => ({ entries: [] }) };
  });
  expect(await checkLink()).toBe(true);
  expect(sizes).toEqual([200, 200, 50]);
  expect((await fetchHistory(100)).map((e) => e.id)).toHaveLength(50); // the part that failed still waits, and still shows
});
