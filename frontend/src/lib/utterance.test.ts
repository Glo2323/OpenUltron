import { describe, expect, it, vi } from 'vitest';
import { evenFor, finishedPauseMs, firstClause, nextFloor, onlyEnglish, oneAtATime, pauseFor, ringSlice, soundsFinished, stopsMidway, sttLanguage, toWav16k, voiceHeard, type Ring } from './utterance';

const ring = (size: number, written: number): Ring => {
  const r: Ring = { buf: new Float32Array(size), pos: written, rate: 16000, stop: () => undefined };
  for (let i = 0; i < written; i++) r.buf[i % size] = i;
  return r;
};

describe('ringSlice', () => {
  it('reads across the wrap', () => expect([...ringSlice(ring(8, 11), 6)]).toEqual([6, 7, 8, 9, 10]));
  it('leaves out what was overwritten', () => expect([...ringSlice(ring(4, 10), 0)]).toEqual([6, 7, 8, 9]));
  it('starts at the first sample', () => expect([...ringSlice(ring(8, 3), -5)]).toEqual([0, 1, 2]));
});

it.each([48000, 44100, 16000])('writes a second of %i Hz audio as a second of 16 kHz WAV', async (rate) => {
  const wav = new DataView(await toWav16k(new Float32Array(rate).fill(0.5), rate).arrayBuffer());
  expect(wav.byteLength).toBe(44 + 16000 * 2);
  expect(wav.getUint32(24, true)).toBe(16000);
  expect(wav.getUint32(40, true)).toBe(32000);
  expect(wav.getInt16(44 + 31998, true)).toBe(16383);
});

describe('soundsFinished', () => {
  it.each(['What time is it?', 'Open Safari.', 'Yes!', 'आज मौसम कैसा है।', '今日の天気はどうですか？', '今天天气怎么样。', 'كيف الطقس اليوم؟', 'Mach die Tür zu.', 'Was ist das?', '¿Por qué?', 'Какая сегодня погода?', 'Ouvre le café.'])('answers at once: %s', (t) =>
    expect(soundsFinished(t)).toBe(true),
  );
  it.each(['Remind me to.', 'Remind me too.', 'I want to open...', 'Tell me about the', 'So, um.', 'Öffne den Browser und.', 'Abre el navegador y.', 'Ouvre le navigateur et.', 'Ricordami domani di.', 'Abra o navegador e.', 'Herinner mij aan het.', 'Открой браузер и.', 'Tarayıcıyı aç ve.', 'ब्राउज़र खोलो और।', ''])('waits for the rest: %s', (t) =>
    expect(soundsFinished(t)).toBe(false),
  );
});

it('starts a long reply at its first natural break', () => {
  expect(firstClause('A rainbow forms when sunlight hits raindrops, and it splits')).toBe('A rainbow forms when sunlight hits raindrops,');
  expect(firstClause('Yes, sir, the door is')).toBe(''); // too short to be worth a break
  expect(firstClause('It is sunny in Phoenix today. Tomorrow, rain')).toBe('');
  expect(firstClause('The total distance is about 384, 400 km')).toBe('');
});

it('keeps the pause from Settings in charge', () => {
  expect(finishedPauseMs(1600)).toBe(640);
  expect(finishedPauseMs(800)).toBe(500);
  expect(finishedPauseMs(3000)).toBe(1200);
});

it.each([
  ['US English', ['en-US', 'en'], 'America/New_York', true],
  ['British English', ['en-GB', 'en-US', 'en'], 'Europe/London', true],
  ['Spanish first', ['es-ES', 'en'], 'Europe/Madrid', false],
  ['German further down', ['en-US', 'en', 'de'], 'Europe/Berlin', false],
  ['Hindi further down', ['en-US', 'hi'], 'America/New_York', false],
  ['Indian English further down', ['en-US', 'en-IN'], 'Europe/London', false],
  ['US English in India', ['en-US', 'en'], 'Asia/Kolkata', false],
  ['the same by its older name', ['en-US'], 'Asia/Calcutta', false],
  ['a browser that says nothing', [], 'America/New_York', false],
])('only English? %s', (_, languages, timeZone, expected) => expect(onlyEnglish(languages, timeZone)).toBe(expected));

it('forces English only on somebody who speaks nothing else', () => {
  expect(sttLanguage('en-IN', true)).toBe('en');
  expect(sttLanguage('en-IN', false)).toBe('');
  expect(sttLanguage('pt-BR', false)).toBe('pt'); // chosen in Settings
});

it('never runs two drafts at once', async () => {
  const drafts = oneAtATime();
  const started: string[] = [];
  const finish: Record<string, (ok: boolean) => void> = {};
  const draft = (name: string) => () => {
    started.push(name);
    return new Promise<string>((ok, no) => (finish[name] = (well) => (well ? ok(name) : no(new Error(name)))));
  };
  expect(drafts.busy()).toBe(false);
  const first = drafts.run(draft('first'));
  const second = drafts.run(draft('second'));
  await Promise.resolve();
  expect(started).toEqual(['first']);
  expect(drafts.busy()).toBe(true);

  finish.first(false); // a failed one doesn't block the next
  await expect(first).rejects.toThrow('first');
  await vi.waitFor(() => expect(started).toEqual(['first', 'second']));
  expect(drafts.busy()).toBe(true);
  finish.second(true);
  expect(await second).toBe('second');
  await vi.waitFor(() => expect(drafts.busy()).toBe(false));
});

describe('a sentence that stops in the middle', () => {
  it.each(['you should be able to ask Claude for a status of', 'I told you to give me the l-', 'So I was...', 'ask Claude for a status of.', 'What is the'])('is one: %s', (t) =>
    expect(stopsMidway(t)).toBe(true),
  );
  it.each(['Turn it on.', 'What is it for?', 'Mach das Licht an.', 'give me a status report', ''])('is none: %s', (t) => expect(stopsMidway(t)).toBe(false));

  it('gets more time, and a whole one no more than before', () => {
    expect(pauseFor(1600, { text: 'ask Claude for a status of' })).toBe(2800);
    expect(pauseFor(1600, {})).toBe(2800); // still being written down
    expect(pauseFor(1600, { text: 'What time is it?' })).toBe(640);
    expect(pauseFor(1600, { text: 'give me a status report' })).toBe(1600);
    expect(pauseFor(1600, { text: '' })).toBe(1600); // writing it down failed
    expect(pauseFor(1600, null)).toBe(1600);
  });
});

describe('voiceHeard', () => {
  const quiet = { floor: 0.009, room: 0.003, speech: true, loudAt: 1000 };
  it('goes on for the soft end of a sentence, but not forever', () => {
    expect(voiceHeard(0.04, 0.018, quiet, 1200)).toBe('clear');
    expect(voiceHeard(0.012, 0.018, quiet, 1200)).toBe('soft');
    expect(voiceHeard(0.012, 0.018, quiet, 2600)).toBe(''); // noise of that level
    expect(voiceHeard(0.004, 0.018, quiet, 1200)).toBe(''); // the room
  });
  it('needs a clear voice to begin', () => {
    expect(voiceHeard(0.012, 0.018, { ...quiet, speech: false }, 1200)).toBe('');
  });
  it('tells soft words from a noisy room', () => {
    const noisy = { ...quiet, floor: 0.03, room: 0.03 };
    expect(voiceHeard(0.03, 0.018, noisy, 1200)).toBe('');
    expect(voiceHeard(0.06, 0.018, noisy, 1200)).toBe('soft');
  });
});

describe('nextFloor', () => {
  const after = (hz: number, level: number, voice: boolean, ms = 1000) => {
    let floor = 0.01;
    for (let t = 0; t < ms; t += 1000 / hz) floor = nextFloor(floor, level, 1000 / hz, voice);
    return floor;
  };
  it('learns the room equally fast on every screen', () => {
    expect(after(60, 0.002, false)).toBeCloseTo(after(180, 0.002, false), 4);
    expect(after(60, 0.002, false)).toBeLessThan(0.005);
  });
  it('does not take the start of a sentence for noise', () => {
    expect(after(180, 0.08, true, 300) * 3).toBeLessThan(0.04); // well under the voice itself
    expect(after(180, 0.08, true, 20000)).toBeGreaterThan(0.03); // steady noise is learned in the end
  });
});

describe('evenFor', () => {
  const after = (levels: (i: number) => number) => {
    const s = { lo: 0, hi: 0, from: 0 };
    let even = 0;
    for (let i = 0; i < 180; i++) even = evenFor(s, levels(i), 1000 + i * 16);
    return even;
  };
  it('knows a fan by its even level', () => expect(after((i) => 0.03 + 0.003 * Math.sin(i))).toBeGreaterThan(2000));
  it('is never long in speech, also in a loud voice', () => expect(after((i) => 0.03 + 0.1 * Math.abs(Math.sin(i / 8)))).toBeLessThan(500));
  it('starts again after a click', () => expect(after((i) => (i === 100 ? 0.2 : 0.03))).toBeLessThan(1400));
});
