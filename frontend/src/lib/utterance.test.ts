import { describe, expect, it, vi } from 'vitest';
import { finishedPauseMs, firstClause, onlyEnglish, oneAtATime, ringSlice, soundsFinished, sttLanguage, toWav16k, type Ring } from './utterance';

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
