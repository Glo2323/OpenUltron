import { afterEach, expect, it, vi } from 'vitest';

const native = vi.hoisted(() => ({ calls: [] as [string, unknown][], fail: false, state: 'off' }));
vi.mock('@tauri-apps/api/core', () => ({
  Channel: class {},
  invoke: async (c: string, a: unknown) => {
    native.calls.push([c, a]);
    if (native.fail) throw { message: 'off' }; // as Android's plugins do
    return { said: 'Alarm set.', state: native.state };
  },
}));

import { loadLink } from './phone';
import { fly, pilotRoutes, whenPilotReady } from './pilot';

const NV = `nvapi-${'a'.repeat(40)}`;
const link = { ...loadLink(), nvidia: NV, gemmaFirst: true };

afterEach(() => void vi.useRealTimers());

it('notices once when Android has started Pilot', async () => {
  vi.useFakeTimers();
  const ready = vi.fn();
  whenPilotReady(ready);
  await vi.advanceTimersByTimeAsync(3000);
  expect(ready).not.toHaveBeenCalled();
  native.state = 'ready';
  await vi.advanceTimersByTimeAsync(3000);
  expect(ready).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});

it('stays quiet once the card is closed', async () => {
  vi.useFakeTimers();
  native.state = 'ready';
  const ready = vi.fn();
  const stop = whenPilotReady(ready);
  vi.advanceTimersByTime(1000); // Android is asked, and the card closes before it answers
  stop();
  await vi.advanceTimersByTimeAsync(3000);
  expect(ready).not.toHaveBeenCalled();
  native.calls.length = 0;
});

it('hands the request and only cloud AIs to the phone', async () => {
  expect(pilotRoutes(link, {}).every((r) => r.url.startsWith('https://') && r.key === NV)).toBe(true);
  expect(pilotRoutes(link, {}).length).toBeGreaterThan(0);
  // A model that can find its way around a phone, not the light one that taps at random.
  expect(JSON.parse(pilotRoutes(link, {})[0].body).model).toBe('nvidia/nemotron-3.5-super-vl-120b-a12b');
  expect(await fly('set an alarm', link, new AbortController().signal)).toBe('Alarm set.');
  expect(native.calls[0]).toMatchObject(['plugin:ultronpilot|fly', { request: 'set an alarm' }]);
});

it('says what is missing', async () => {
  native.calls.length = 0;
  expect(await fly('x', { ...link, nvidia: '' }, new AbortController().signal)).toContain('AI key');
  expect(native.calls).toEqual([]);
  native.fail = true;
  expect(await fly('x', link, new AbortController().signal)).toContain('switched off');
});

it('has a second AI to ask when Google’s first one is overloaded', () => {
  const google = pilotRoutes({ ...link, nvidia: '', google: 'AIza-fake' }, {}).map((r) => JSON.parse(r.body).model);
  expect(google).toEqual(['gemini-3.8-flash', 'gemini-3.5-flash-lite']);
});
