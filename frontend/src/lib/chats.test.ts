import { beforeEach, expect, it, vi } from 'vitest';
import { conversation, deleteChat, MAIN, MAX_LINES, newChat, openChat, readChats, renameChat, saveTurn, setLines, switchChat } from './chats';

let kept: Map<string, string>;
beforeEach(() => {
  kept = new Map();
  vi.stubGlobal('localStorage', { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => kept.set(k, v) });
});
const texts = () => openChat().lines.map((l) => l.text);

it('starts with the main chat, also when what was saved is unreadable', () => {
  expect(readChats()).toMatchObject({ open: MAIN, list: [{ id: MAIN, title: 'Main chat' }] });
  for (const bad of ['{half', 'null', '{"list":5,"open":"gone"}']) {
    kept.set('ultron.phone.chats', bad);
    expect(openChat().id).toBe(MAIN);
  }
});

it('keeps every chat to itself, named after its first question', () => {
  saveTurn(MAIN, 'Plan my day', 'Done.');
  const { open } = newChat();
  expect(texts()).toEqual([]);
  saveTurn(open, 'What is a comet?', 'Ice and dust.');
  saveTurn(open, 'How big?', 'A few km.');
  expect(openChat().title).toBe('What is a comet?');
  expect(texts()).toEqual(['What is a comet?', 'Ice and dust.', 'How big?', 'A few km.']);
  switchChat(MAIN);
  expect(texts()).toEqual(['Plan my day', 'Done.']);
});

it('gives every chat its own yes, and the main one the id the PC knows', () => {
  expect(conversation()).toBe('voice');
  const { open } = newChat();
  expect(conversation()).toBe(`voice-${open}`);
});

it('stays in its chat when another tab opens one', () => {
  const { open } = newChat();
  saveTurn(open, 'private', 'ok');
  kept.set('ultron.phone.chats', JSON.stringify({ ...readChats(), open: MAIN }));
  expect(readChats().open).toBe(open);
});

it('drops new chats nobody wrote in', () => {
  newChat();
  newChat();
  expect(readChats().list).toHaveLength(2);
});

it('renames a chat, but never to nothing', () => {
  const { open } = newChat();
  renameChat(open, '  Space  ');
  expect(renameChat(open, '   ').list[0].title).toBe('Space');
  saveTurn(open, 'What is a comet?', 'Ice.');
  expect(openChat().title).toBe('Space');
});

it('deletes a chat, and only empties the main one', () => {
  saveTurn(MAIN, 'a', 'b');
  const { open } = newChat();
  saveTurn(open, 'secret', 'c');
  expect(deleteChat(open).open).toBe(MAIN);
  expect(kept.get('ultron.phone.chats')).not.toContain('secret');
  const after = deleteChat(MAIN);
  expect(after.list).toEqual([{ id: MAIN, title: 'Main chat', lines: [] }]);
  expect(after.clearedAt).toBeGreaterThan(0);
});

it('keeps the newest lines of a long chat', () => {
  setLines(MAIN, Array.from({ length: MAX_LINES }, (_, i) => ({ ts: i, role: 'user' as const, text: String(i) })));
  saveTurn(MAIN, 'last', 'reply');
  expect(texts()).toHaveLength(MAX_LINES);
  expect(texts()[MAX_LINES - 1]).toBe('reply');
});

it('says so when the storage is full, and loses nothing saved before', () => {
  saveTurn(MAIN, 'a', 'b');
  vi.stubGlobal('localStorage', { getItem: (k: string) => kept.get(k) ?? null, setItem: () => { throw new Error('QuotaExceededError'); } });
  expect(() => saveTurn(MAIN, 'c', 'd')).toThrow();
  expect(texts()).toEqual(['a', 'b']);
});
