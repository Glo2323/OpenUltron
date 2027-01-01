/**
 * One spoken sentence for the local ears (Whisper), cut straight out of the mic's ring
 * buffer: no recorder to stop, encode and decode again, and the half second before the
 * voice was noticed is still there, so the first word isn't clipped.
 */
import { deviceTimeZone } from './timezone';

/** The last seconds of raw mic audio. `pos` counts every sample ever written. */
export type Ring = { buf: Float32Array; pos: number; rate: number; stop: () => void };

/** Samples [from, to) of the ring; what was already overwritten is left out. */
export function ringSlice(ring: Ring, from: number, to = ring.pos): Float32Array<ArrayBuffer> {
  const start = Math.max(0, Math.floor(from), Math.floor(to) - ring.buf.length);
  const out = new Float32Array(Math.max(0, Math.floor(to) - start));
  for (let i = 0; i < out.length; i++) out[i] = ring.buf[(start + i) % ring.buf.length];
  return out;
}

const toInt16 = (v: number) => Math.max(-1, Math.min(1, v)) * 32767;

/** 16 kHz mono WAV (what Whisper works in): a third of the upload of a 48 kHz one. */
export function toWav16k(samples: Float32Array, rate: number): Blob {
  const step = rate / 16000;
  const n = Math.floor(samples.length / step);
  const view = new DataView(new ArrayBuffer(44 + n * 2));
  const text = (at: number, s: string) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, 'RIFF');
  view.setUint32(4, 36 + n * 2, true);
  text(8, 'WAVEfmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, 16000, true);
  view.setUint32(28, 32000, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, 'data');
  view.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) {
    // average the samples each one replaces, so high tones don't fold into speech
    const from = Math.floor(i * step);
    const to = Math.max(from + 1, Math.floor((i + 1) * step));
    let sum = 0;
    for (let j = from; j < to; j++) sum += samples[j];
    view.setInt16(44 + i * 2, toInt16(sum / (to - from)), true);
  }
  return new Blob([view.buffer as ArrayBuffer], { type: 'audio/wav' });
}

/** Words people stop on while thinking of the rest: "and", "to", "because"... A word that
 *  also ends whole sentences ("Mach die Tür zu.") is left out: it would slow those down. */
const STOPPED_ON = [
  'a an the and or but so because if when then than to of for from with in on at by about my your is are um+ uh+ er+ hmm+ like maybe',
  'too', // how Whisper hears a last "to"
  'und oder aber weil dass wenn für mit von der den dem eine einen meine meinen', // German
  'y o pero porque que de del para con por en el los las un una mi', // Spanish
  'et ou mais du des pour avec dans le les une mon', // French
  'e ma perché che di per il', // Italian
  'mas com em um uma', // Portuguese
  'of maar omdat het een van met voor naar', // Dutch
  'i lub ale że z w na', // Polish
  'и или но что чтобы в на с для к', // Russian
  'і й або але що щоб', // Ukrainian
  've veya ama için ile', // Turkish
  'और या लेकिन', // Hindi
].join(' ').replace(/ /g, '|');
// \b only knows a-z, so the word's start is spelled out
const UNFINISHED = new RegExp(`(?:^|[^\\p{L}\\p{M}])(?:${STOPPED_ON})[^\\p{L}\\p{M}\\p{N}]*$`, 'iu');

/** Does this read as a whole sentence? Then there's no need to wait the full pause. */
export function soundsFinished(text: string): boolean {
  const t = text.trim();
  return /[.!?…।。！？؟۔]["”'’»」]?$/.test(t) && !/(\.\.\.|…)["”'’»」]?$/.test(t) && !UNFINISHED.test(t);
}

/** English words that hardly ever end a sentence. Whisper writes a full stop behind them too. */
const NEVER_LAST = /\b(?:a|the|my|your|of|and|because)[.…]*$/i;

/** Does this stop in the middle ("a status of", "give me the l-")? With a full stop behind
 *  it, as in "Turn it on.", it may well be a whole sentence. */
export function stopsMidway(text: string): boolean {
  const t = text.trim();
  return NEVER_LAST.test(t) || /[\p{L}\p{M}]-$|(\.\.\.|…)$/u.test(t) || (UNFINISHED.test(t) && !/[.!?।。！？؟۔]["”'’»」]?$/.test(t));
}

const MIDWAY_MS = 1200;

/** How long to stay quiet before the sentence is answered. `draft` is what was written down
 *  so far: null when nothing is being written, without `text` while that still runs (the
 *  answer needs it anyway, so waiting a little for it costs nothing). */
export function pauseFor(pauseMs: number, draft: { text?: string } | null): number {
  if (!draft) return pauseMs;
  if (draft.text === undefined || stopsMidway(draft.text)) return pauseMs + MIDWAY_MS;
  return soundsFinished(draft.text) ? finishedPauseMs(pauseMs) : pauseMs;
}

/** The room's noise, followed in time and not in frames: a 180 Hz screen learned it three
 *  times as fast. A level that may be a voice counts ten times less, or the first syllables
 *  of a sentence raise the limit that the sentence has to pass. */
export const nextFloor = (floor: number, level: number, ms: number, voice: boolean): number =>
  floor + (Math.min(level, 0.05) - floor) * (1 - 0.98 ** ((Math.min(Math.max(ms, 0), 100) * 60) / 1000 / (voice ? 10 : 1)));

/** The level since it was last uneven: its lowest and highest, and when that began. */
export type Steady = { lo: number; hi: number; from: number };
const UNEVEN = 2.5; // in 2 s, speech varies by a factor of 5 and more, a fan by less than 1.5

/** How long (ms) the level has been even. Its size says little: noise right at the limit
 *  dips below it all the time, and a loud voice stays above it for 3 s. */
export function evenFor(s: Steady, level: number, t: number): number {
  s.lo = Math.min(s.lo, level);
  s.hi = Math.max(s.hi, level);
  if (!s.from || s.hi > s.lo * UNEVEN) Object.assign(s, { lo: level, hi: level, from: t });
  return t - s.from;
}

const SOFT_MS = 1500;

/** Is the voice still there? Starting needs a clear voice, but the last words of a sentence
 *  are often softer, so less is enough to go on. Only for a moment after the last clear
 *  word: noise of that level must not keep a sentence open. `room` is the noise from just
 *  before the voice: the first syllables raise `floor`. */
export function voiceHeard(
  level: number,
  threshold: number,
  vad: { floor: number; room: number; speech: boolean; loudAt: number },
  now: number,
): 'clear' | 'soft' | '' {
  if (level > Math.max(threshold, vad.floor * 3)) return 'clear';
  const soft = Math.max(threshold * 0.5, vad.room * 1.5);
  return vad.speech && level > soft && now - vad.loudAt < SOFT_MS ? 'soft' : '';
}

/** The first part of a reply to say, if a long first sentence has a natural break: its
 *  voice is ready sooner than the whole sentence's. '' when there is none yet. */
export function firstClause(text: string): string {
  return text.match(/^[^.!?…।]{24,}?[^\d\s][,;:](?=\s)/)?.[0] ?? '';
}

/** How long to stay quiet before a finished sentence is answered: well under the pause
 *  set in Settings, which stays the limit for one that sounds unfinished. */
export const finishedPauseMs = (pauseMs: number): number => Math.max(500, pauseMs * 0.4);

/** Runs one job at a time. `run` starts at once when nothing is running, and otherwise
 *  waits its turn; check `busy` first for a job that isn't worth queueing. */
export function oneAtATime() {
  let last: Promise<unknown> | null = null;
  return {
    busy: () => last !== null,
    run<T>(job: () => Promise<T>): Promise<T> {
      const result = last ? last.then(job, job) : job(); // a failed job doesn't stop the next
      last = result;
      const done = () => {
        if (last === result) last = null;
      };
      result.then(done, done);
      return result;
    },
  };
}

/** Does this browser point to somebody who speaks only English? Every language it lists
 *  has to be English, and nothing may point to India: many there run in US English. */
export function onlyEnglish(
  languages: readonly string[] = navigator.languages,
  timeZone: string = deviceTimeZone(),
): boolean {
  if (!languages.length || /^Asia\/(Kolkata|Calcutta)$/.test(timeZone)) return false;
  return languages.every((l) => /^en\b/i.test(l) && !/-IN$/i.test(l));
}

/**
 * The language Whisper should expect; '' lets it work that out, which takes as long as
 * writing the sentence down. en-IN is what everybody starts with, and Settings doesn't
 * offer every language, so it only means English for somebody who speaks nothing else.
 */
export function sttLanguage(lang: string, english: boolean): string {
  return lang === 'en-IN' && !english ? '' : lang.split('-')[0];
}
