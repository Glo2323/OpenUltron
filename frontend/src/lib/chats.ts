/**
 * The phone's saved chats. The main chat is the one shared with a linked PC (lib/phone.ts); every
 * other chat stays on the phone and keeps its own context. Only questions to the AI and their
 * answers are kept, like in the shared history: what a command read out is not stored.
 */
export type ChatLine = { ts: number; role: 'user' | 'ultron'; text: string };
export type Chat = { id: string; title: string; lines: ChatLine[] };
export type Chats = { open: string; list: Chat[]; clearedAt: number }; // newest first; clearedAt: main chat deleted

export const MAIN = 'main';
export const MAX_LINES = 400; // per chat, like the queue for the PC
const KEY = 'ultron.phone.chats';

let here = ''; // the chat this page shows: another browser tab may show another one

export function readChats(): Chats {
  let saved: Partial<Chats> = {};
  try {
    saved = JSON.parse(localStorage.getItem(KEY) || '{}') ?? {};
  } catch {
    /* unreadable: start over */
  }
  const list = Array.isArray(saved.list) ? saved.list : [];
  if (!list.some((c) => c.id === MAIN)) list.push({ id: MAIN, title: 'Main chat', lines: [] });
  here = [here, saved.open].find((id) => list.some((c) => c.id === id)) ?? MAIN;
  return { open: here, list, clearedAt: saved.clearedAt ?? 0 };
}

/** The PC ties an action that waits for a yes to this: a yes in one chat must not answer another. */
export function conversation(): string {
  const { open } = readChats();
  return open === MAIN ? 'voice' : `voice-${open}`;
}

export const openChat = (all = readChats()): Chat => all.list.find((c) => c.id === all.open)!;

/** Throws when the phone's storage is full; what was saved before stays. */
function write(all: Chats): Chats {
  localStorage.setItem(KEY, JSON.stringify(all));
  here = all.open;
  return all;
}

const change = (id: string, patch: (c: Chat) => Partial<Chat>): Chats => {
  const all = readChats();
  return write({ ...all, list: all.list.map((c) => (c.id === id ? { ...c, ...patch(c) } : c)) });
};

export const setLines = (id: string, lines: ChatLine[]): Chats => change(id, () => ({ lines: lines.slice(-MAX_LINES) }));

/** Add one question and its answer. The first question names the chat. */
export function saveTurn(id: string, user: string, reply: string): Chats {
  const ts = Date.now() / 1000;
  return change(id, (c) => ({
    title: c.title || user.slice(0, 40),
    lines: [...c.lines, { ts, role: 'user' as const, text: user }, { ts, role: 'ultron' as const, text: reply }].slice(-MAX_LINES),
  }));
}

/** Open a new chat. Chats nobody wrote in are dropped. */
export function newChat(): Chats {
  const all = readChats();
  const id = crypto.randomUUID();
  return write({ ...all, open: id, list: [{ id, title: '', lines: [] }, ...all.list.filter((c) => c.id === MAIN || c.lines.length)] });
}

export const switchChat = (id: string): Chats => write({ ...readChats(), open: id });

export const renameChat = (id: string, title: string): Chats => change(id, (c) => ({ title: title.trim().slice(0, 60) || c.title }));

/** Delete a chat and open the main one. The main chat itself is emptied. */
export function deleteChat(id: string): Chats {
  if (id === MAIN) return write({ ...change(MAIN, () => ({ title: 'Main chat', lines: [] })), clearedAt: Date.now() / 1000 });
  const all = readChats();
  return write({ ...all, open: MAIN, list: all.list.filter((c) => c.id !== id) });
}
