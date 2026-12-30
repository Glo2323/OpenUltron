import { expect, it, vi } from 'vitest';
import { tipDue, tipShown } from './supportStats';

const at = (day: number, hour: number) => new Date(2026, 11, day, hour).getTime();

it('asks for a tip once a day, and only after three answers', () => {
  const kept = new Map<string, string>();
  vi.stubGlobal('localStorage', { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => kept.set(k, v) });
  const chat = (answers: number) => Array(answers).fill([{ role: 'user' }, { role: 'ultron' }]).flat();
  expect(tipDue(chat(2), at(16, 9))).toBe(false);
  expect(tipDue(chat(3), at(16, 9))).toBe(true);
  tipShown(at(16, 9));
  expect(tipDue(chat(3), at(16, 23))).toBe(false);
  expect(tipDue(chat(3), at(17, 8))).toBe(true); // the next morning, though not 24 hours later
});
