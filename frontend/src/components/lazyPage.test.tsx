import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { reloadIfUpdated } from './lazyPage';

const reload = vi.fn();
const server = vi.fn();

beforeEach(() => {
  const kept = new Map<string, string>();
  vi.stubGlobal('sessionStorage', { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => kept.set(k, v) });
  vi.stubGlobal('window', { location: { reload } });
  vi.stubGlobal('fetch', server);
  server.mockResolvedValue({ ok: true });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

it('reloads for a new version, but only once', async () => {
  await reloadIfUpdated(() => true);
  await reloadIfUpdated(() => true);
  expect(reload).toHaveBeenCalledTimes(1);
  expect(server).toHaveBeenCalledWith('/index.html', { cache: 'no-store' });
});

it('keeps the window when the server is down, and still reloads once it is back', async () => {
  server.mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValueOnce({ ok: false });
  await reloadIfUpdated(() => true);
  await reloadIfUpdated(() => true);
  expect(reload).not.toHaveBeenCalled();
  await reloadIfUpdated(() => true);
  expect(reload).toHaveBeenCalledTimes(1);
});

it('does not reload once another page is open', async () => {
  await reloadIfUpdated(() => false);
  expect(reload).not.toHaveBeenCalled();
});
