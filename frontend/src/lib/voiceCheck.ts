/**
 * "Is the owner talking?" for one utterance of the Ultron window.
 *
 * The browser ears and the local Whisper ears both cut the sentence out of the ring
 * buffer of raw mic audio, and POST it as raw 16-bit mono PCM to /v1/ultron/voice/check, which answers { owner, score, too_short? }.
 *
 * The server decides about short clips too: normally they pass (they can't be
 * judged), but while a send/post/PC action waits for a yes they don't (#81).
 * A broken check fails open: it must never make Ultron deaf.
 */
import { authHeaders } from './api';
import { hub } from './phone';

/** owner: answer it. short: rejected only because it was too short to judge. */
export type Verdict = { owner: boolean; short: boolean };

const OWNER: Verdict = { owner: true, short: false };
// A hung server must not hang the reply: give up and fail open (the check takes ~0.3 s).
const CHECK_TIMEOUT_MS = 2000;

/** Server voice check of raw 16-bit mono PCM at `rate` Hz. */
export async function checkOwnerPcm(pcm: Int16Array<ArrayBuffer>, rate: number): Promise<Verdict> {
  try {
    const r = await fetch(`${hub()}/v1/ultron/voice/check?rate=${rate}&conv=voice`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/octet-stream' }),
      body: pcm,
      signal: AbortSignal.timeout(CHECK_TIMEOUT_MS),
    });
    // A refused clip (e.g. a 192 kHz mic is over the rate cap) isn't a pass: judge it
    // like no audio, so it still can't answer a pending yes (#81).
    if (!r.ok && pcm.length) return checkNoAudio();
    const d = await r.json();
    console.info('[ultron] voice check', d.score);
    return { owner: d.owner !== false, short: d.too_short === true };
  } catch (e) {
    console.warn('[ultron] voice check failed:', e);
    return OWNER;
  }
}

/** No audio for an utterance (no mic buffer, or it couldn't be decoded): an empty
 * clip, which the server lets through unless a yes is pending. */
export const checkNoAudio = (): Promise<Verdict> => checkOwnerPcm(new Int16Array(0), 16000);

/** Whether to answer this. A "no" too short to judge always counts: declining harms nobody. */
export const mayAct = (said: string, v: Verdict): boolean =>
  v.owner || (v.short && /^\W*(?:no|nope|cancel|don['’]?t)(?:[\s,.!]+(?:that|it|thanks?|thank you|please|sir|ultron|cancel|do|don['’]?t))*\W*$/i.test(said));

/** What the window shows for an utterance it didn't act on. */
export function ignoredNote(said: string, v: Verdict): string {
  return v.short
    ? `Didn't act on “${said}”: too short to tell it's you. Say a bit more, like “yes, please, Ultron” or “no, cancel that”, or type it.`
    : `Ignored “${said}” (not your voice).`;
}

/** Is this system line one of ignoredNote's? The transcript hides other system lines. */
export const isIgnoredNote = (text: string): boolean =>
  text.startsWith('Didn\'t act on “') || text.endsWith('(not your voice).');
