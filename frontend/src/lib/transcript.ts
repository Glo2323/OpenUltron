/** The transcript: his answers here, and what he said on his own or in the desktop app. */
export type Line = {
  role: 'user' | 'ultron' | 'system';
  text: string;
  meta?: string;
  /** Lines from the PC have one, so that none is shown twice. */
  id?: string;
};
export type ServerLine = { id: string; ts: number; role: 'user' | 'ultron'; text: string; kind?: string };
export type Work = { state: 'working' | 'needs_you' | 'waiting'; text: string };

const KEEP = 61;

/** Add the lines that aren't there yet. While an answer is being written, its question
 *  and its own line stay last: the page rewrites the end of the list. */
export function addLines(log: Line[], lines: Line[], answering = false): Line[] {
  const known = new Set(log.map((l) => l.id).filter(Boolean));
  const fresh = lines.filter((l) => l.id && !known.has(l.id) && known.add(l.id));
  if (!fresh.length) return log;
  const asked = answering ? log.map((l) => l.role === 'user' && !l.id).lastIndexOf(true) : -1;
  const at = asked < 0 ? log.length : asked;
  return [...log.slice(0, at), ...fresh, ...log.slice(at)].slice(-KEEP);
}

/** Put the saved chat before what arrived while it loaded. A conversation that was
 *  already going on here stays as it is. */
export function withPast(log: Line[], past: Line[]): Line[] {
  if (log.some((l) => !l.id)) return log;
  return addLines(past, log);
}

/** The status word. What he does with you right now comes before the work behind it. */
export function statusWord(phase: 'idle' | 'listening' | 'thinking' | 'speaking', listening: string, work: Work | null): string {
  if (phase === 'listening') return listening;
  if (phase !== 'idle') return { thinking: 'Processing', speaking: 'Speaking' }[phase];
  return work ? { working: 'Working', needs_you: 'Needs you', waiting: 'Waiting' }[work.state] : 'Standby';
}
