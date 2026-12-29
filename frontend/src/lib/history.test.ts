import { afterEach, expect, it, vi } from 'vitest';
import { fetchHistory } from './phone';

afterEach(() => vi.unstubAllGlobals());

it('shows no history when the server answers something else (#339)', async () => {
  vi.stubGlobal('window', {});
  vi.stubGlobal('localStorage', { getItem: () => null });
  vi.stubGlobal('fetch', async () => ({ ok: true, json: async () => ({}) }));
  expect(await fetchHistory()).toEqual([]);
});
