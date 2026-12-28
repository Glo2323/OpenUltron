import { afterEach, expect, it, vi } from 'vitest';
import { awake, giveUp, playOut } from './awake';

const context = (state: string, resume: () => Promise<void>) => ({ state, resume, close: vi.fn(async () => undefined) }) as unknown as AudioContext;

afterEach(() => (vi.useRealTimers(), vi.unstubAllGlobals()));

it('keeps an audio context that wakes', async () => {
  const ctx = context('running', async () => undefined);
  expect(await awake(ctx)).toBe(ctx);
});

it('replaces one whose resume never answers', async () => {
  vi.useFakeTimers();
  const fresh = context('running', async () => undefined);
  vi.stubGlobal('AudioContext', function () { return fresh; });
  const stuck = context('suspended', () => new Promise(() => undefined));
  const got = awake(stuck);
  await vi.advanceTimersByTimeAsync(1000);
  expect(await got).toBe(fresh);
  expect(stuck.close).toHaveBeenCalled();
});

const source = () => ({ start: vi.fn(), stop: vi.fn(), onended: null as null | (() => void) }) as unknown as AudioBufferSourceNode;

it('goes on without sound when the audio stays asleep, and waits only once', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('document', { hidden: false });
  const asleep = context('suspended', () => new Promise(() => undefined));
  const first = source();
  const done = vi.fn();
  void playOut(asleep, first).then(done);
  await vi.advanceTimersByTimeAsync(2000);
  expect(done).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(1000);
  expect(done).toHaveBeenCalled();
  expect(first.stop).toHaveBeenCalled();
  const next = source();
  await playOut(asleep, next);
  expect(next.start).not.toHaveBeenCalled();
});

it('plays a long answer to its end', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('document', { hidden: false });
  const src = source();
  const done = vi.fn();
  void playOut(context('running', async () => undefined), src).then(done);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(done).not.toHaveBeenCalled();
  src.onended?.(new Event('ended'));
  await vi.advanceTimersByTimeAsync(0);
  expect(done).toHaveBeenCalled();
});

it('does not give up while the phone is locked', async () => {
  vi.useFakeTimers();
  const page = { hidden: true };
  vi.stubGlobal('document', page);
  const quit = vi.fn();
  giveUp(() => false, quit, 3);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(quit).not.toHaveBeenCalled();
  page.hidden = false;
  await vi.advanceTimersByTimeAsync(3000);
  expect(quit).toHaveBeenCalledTimes(1);
});
