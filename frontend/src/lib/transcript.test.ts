import { describe, expect, it } from 'vitest';
import { addLines, statusWord, withPast, type Line } from './transcript';

const event = (id: string, text = id): Line => ({ id, role: 'ultron', text });
const mine = (text: string): Line => ({ role: 'user', text });
const reply = (text: string): Line => ({ role: 'ultron', text });

describe('addLines', () => {
  it('shows each line once, however often the PC sends it', () => {
    const once = addLines([mine('hi')], [event('a'), event('a'), event('b')]);
    expect(once.map((l) => l.text)).toEqual(['hi', 'a', 'b']);
    expect(addLines(once, [event('a'), event('b')])).toBe(once);
  });

  it('keeps the answer that is being written at the end', () => {
    const log = addLines([mine('old'), reply('x'), mine('new'), reply('')], [event('done')], true);
    expect(log.map((l) => l.text)).toEqual(['old', 'x', 'done', 'new', '']);
  });

  it('keeps the list short', () => {
    const log = addLines(Array.from({ length: 80 }, (_, i) => mine(`${i}`)), [event('a')]);
    expect(log.length).toBeLessThan(65);
    expect(log[log.length - 1].id).toBe('a');
  });
});

describe('withPast', () => {
  it('puts the saved chat before a line that came first, without doubles', () => {
    const past = [event('1'), event('2')];
    expect(withPast([event('2'), event('3')], past).map((l) => l.id)).toEqual(['1', '2', '3']);
    expect(withPast([], past)).toBe(past);
  });

  it('leaves a conversation alone', () => {
    const log = [mine('hi'), reply('hello')];
    expect(withPast(log, [event('1')])).toBe(log);
  });
});

describe('statusWord', () => {
  const work = { state: 'working', text: 'calc: running the tests' } as const;
  it('says Standby only when nothing is going on', () => {
    expect(statusWord('idle', 'Listening', null)).toBe('Standby');
    expect(statusWord('idle', 'Listening', work)).toBe('Working');
    expect(statusWord('idle', 'Listening', { ...work, state: 'waiting' })).toBe('Waiting');
    expect(statusWord('idle', 'Listening', { ...work, state: 'needs_you' })).toBe('Needs you');
  });
  it('puts the conversation first', () => {
    expect(statusWord('listening', 'Listening', work)).toBe('Listening');
    expect(statusWord('thinking', '', work)).toBe('Processing');
    expect(statusWord('speaking', '', work)).toBe('Speaking');
  });
});
