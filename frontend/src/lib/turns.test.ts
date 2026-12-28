import { afterEach, describe, expect, it, vi } from 'vitest';
import { turnEnd } from './turns';

const reply = (state: string, text = '') => new Response(JSON.stringify({ state, text }));
const never = () => new AbortController().signal;

describe('turnEnd', () => {
  afterEach(() => void vi.unstubAllGlobals());

  it('waits for the PC, also when the network needs a moment', async () => {
    const answers = [reply('running', 'On it.'), null, reply('done', 'On it. Done.')];
    vi.stubGlobal('fetch', async () => {
      const next = answers.shift();
      if (!next) throw new TypeError('Load failed');
      return next;
    });
    expect(await turnEnd('t', never(), 1)).toEqual({ state: 'done', text: 'On it. Done.' });
  });

  it('never calls it done when the PC cannot say so', async () => {
    vi.stubGlobal('fetch', async () => new Response('', { status: 404 }));
    expect((await turnEnd('t', never(), 1)).state).toBe('unknown');
    vi.stubGlobal('fetch', async () => Promise.reject(new TypeError('Load failed')));
    expect((await turnEnd('t', never(), 1)).state).toBe('unreachable');
  });

  it('stops asking when you move on', async () => {
    const stop = new AbortController();
    vi.stubGlobal('fetch', async () => reply('running'));
    setTimeout(() => stop.abort(), 20);
    await expect(turnEnd('t', stop.signal, 1)).rejects.toThrow();
  });
});
