/**
 * A prompt sent to the PC goes on when this phone's stream breaks: iOS cuts it when you lock the
 * phone or open another app. When you come back, the PC is asked how it ended (phone_turns.py),
 * so Ultron says what happened there and never guesses.
 */
import { authHeaders } from './api';
import { hub } from './phone';

export type TurnEnd = { state: 'done' | 'failed' | 'stopped' | 'unknown' | 'unreachable'; text: string };
const LONGEST = 15 * 60_000;
const wait = (ms: number, signal: AbortSignal) =>
  new Promise<void>((ok) => {
    const end = () => (clearTimeout(timer), signal.removeEventListener('abort', end), ok());
    const timer = setTimeout(end, ms);
    signal.addEventListener('abort', end);
  });

/** Waits for the PC to finish *turn*. Throws when *signal* aborts. */
export async function turnEnd(turn: string, signal: AbortSignal, pause = 1500): Promise<TurnEnd> {
  const until = Date.now() + LONGEST;
  for (let misses = 0; misses < 8 && Date.now() < until; ) {
    signal.throwIfAborted();
    try {
      const r = await fetch(`${hub()}/v1/ultron/reply/status?turn_id=${turn}`, { headers: authHeaders(), cache: 'no-store', signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]) });
      if (r.status === 404 || r.status === 403) return { state: 'unknown', text: '' }; // an older PC, or unpaired
      if (!r.ok) throw new Error(String(r.status));
      const got = (await r.json()) as { state: string; text: string };
      if (got.state !== 'running') return got as TurnEnd;
      misses = 0;
    } catch {
      signal.throwIfAborted();
      misses++; // just back from the lock screen the network may need a moment
    }
    await wait(pause, signal);
  }
  return { state: 'unreachable', text: '' };
}

/** You pressed stop: the PC stops before its next step. */
export const cancelTurn = (turn: string): void =>
  void fetch(`${hub()}/v1/ultron/reply/cancel`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ turn_id: turn }),
    keepalive: true,
  }).catch(() => undefined);

/** What to say when there is no answer to show. */
export const TURN_NOTES: Record<Exclude<TurnEnd['state'], 'done'>, string> = {
  failed: 'Your PC ran into an error before it finished. Check what was done before you ask again.',
  stopped: 'Stopped before it finished.',
  unknown: 'The connection broke, and your PC doesn’t know how that request ended. Check before you ask again.',
  unreachable: 'Your PC stopped answering, so I can’t tell whether that finished. Check before you ask again.',
};
