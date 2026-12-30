/**
 * "Read my notifications", "Any messages from Ravi?" and "Reply to Ravi that I'm on my way", without an AI:
 * the words stay between this phone and its voice (NoticePlugin.kt). A reply goes out only after your yes.
 */
import { invoke } from '@tauri-apps/api/core';

type Notice = { key: string; app: string; who: string; text: string; code: boolean; hidden?: boolean; chat: boolean; canReply: boolean };
type Ask = { do: 'read'; chats: boolean; from: string } | { do: 'reply'; to: string; text: string };

// Not \W: that also strips Hindi letters.
const START = /^[^\p{L}\p{M}\p{N}]*(?:(?:hey|ok|okay)\s+)?(?:ultron[\s,.!]+)?(?:(?:please|can you|could you)\s+)*/iu;
const END = /(?:[\s,]+(?:please|ultron|sir))*[\s.!?।]*$/iu;
const WHAT = '(?:text )?(notifications?|messages?|texts)'; // not "text": "read the text" is for the camera
const FROM = '(?: (?:from|on|in) (?:my )?(.{2,40}?))?';
const READ: [RegExp, (m: RegExpMatchArray) => [string, string | undefined]][] = [
  [new RegExp(`^(?:read|check|tell me)(?: out)?(?: me)?(?: all)?(?: of)?(?: (?:my|the|any))?(?: (?:new|latest|last|unread|recent))? ${WHAT}(?: (?:aloud|out loud|to me|out))?${FROM}$`, 'i'), (m) => [m[1], m[2]]],
  [new RegExp(`^(?:(?:do i have|have i got|did i get|are there|is there) )?any (?:new |unread )?${WHAT}${FROM}$`, 'i'), (m) => [m[1], m[2]]],
  [new RegExp(`^(?:read|check)(?: out)?(?: me)? my (?:new |latest |unread )?(.{2,30}?) ${WHAT}$`, 'i'), (m) => [m[2], m[1]]],
  [/^did (?!you\b|i\b|we\b|they\b|it\b)(.{2,40}?) (?:text|message|write to|write)(?: me)?(?: back)?$/i, (m) => ['messages', m[1]]],
  [/^(?:what did i miss|what have i missed|did i miss anything)$/i, () => ['notifications', '']],
];
const REPLY = /^(?:reply|answer|respond|write back) to (.{2,40}?)(?:\s*[:,]\s*|\s+(?:that|saying|and say|and tell (?:him|her|them)(?: that)?)\s+)(.{1,500})$/i;

const ON_PHONE = /\s+(?:on|from) (?:my|the|this) phone$/i;

/** What you want with your notifications, or null: then it is something else. *linked*: the PC answers, unless you say "on my phone". */
export function noticeAsk(said: string, linked = false): Ask | null {
  const all = said.replace(/’/g, "'").trim().replace(START, '');
  const words = all.replace(END, '');
  if (linked && !ON_PHONE.test(words)) return null;
  const text = words.replace(ON_PHONE, '');
  // Your words as you said them: a "?" or a "please" at the end belongs to the message.
  const back = (linked ? text : all).match(REPLY);
  if (back) return { do: 'reply', to: back[1], text: back[2] };
  for (const [pattern, take] of READ) {
    const m = text.match(pattern);
    if (!m) continue;
    const [what, from = ''] = take(m);
    return { do: 'read', chats: !/^notif/i.test(what), from };
  }
  return null;
}

const MOST = 5;
const plain = (s: string) => s.toLowerCase().normalize('NFC').replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ').trim();
/** Of that app or person: "ravi" is "Ravi Kumar", not "Travis". */
const isOf = (n: Notice, name: string) => [n.app, n.who].some((x) => ` ${plain(x)} `.includes(` ${plain(name)} `));
const short = (s: string, most: number) => (s.length > most ? `${s.slice(0, most).replace(/\s+\S*$/, '')}…` : s);
const speakable = (s: string) => s.replace(/https?:\/\/\S+/gi, 'a link').replace(/\s+/g, ' ').trim();
const stop = (s: string) => (/[.!?…।]$/.test(s) ? s : `${s}.`);

/** Android 15 and newer hide some messages from apps like Ultron, and who wrote them. */
const secret = (app: string, many: number, chat: boolean) => {
  const [what, it] = many > 1 ? [`${many} ${chat ? 'messages' : 'notifications'}`, 'them'] : [`this ${chat ? 'message' : 'notification'}`, 'it'];
  return `Android hides ${what} from me. Open ${app || 'the app'} to read ${it}.`;
};
/** After "none from Ravi": one of these could be his. */
const couldBe = (all: Notice[]) => {
  const apps = [...new Set(all.filter((n) => n.hidden && n.chat).map((n) => n.app || 'another app'))];
  return apps.length ? ` But Android hides a message in ${apps.join(' and ')} from me, and who sent it. Open ${apps.length > 1 ? 'them' : apps[0]} to see.` : '';
};

function line(n: Notice): string {
  const who = speakable(n.who);
  const text = short(speakable(n.text), 200);
  if (n.code) return `${n.app || 'An app'}: a code. I don't read those aloud.`;
  return stop([n.app, n.chat && who && text ? `${who} says, ${text}` : [who, text].filter(Boolean).join(', ')].filter(Boolean).join(': '));
}

/** The notifications in words, the newest first. */
export function readOut(all: Notice[], ask: { chats: boolean; from: string }): string {
  const of = all.filter((n) => (!ask.chats || n.chat) && (!ask.from || isOf(n, ask.from)));
  const what = ask.chats ? 'message' : 'notification';
  if (!of.length) return `No new ${what}s${ask.from ? ` from ${ask.from}` : ''}.${ask.from ? couldBe(all) : ''}`;
  // What an app has hidden is said once, not once for each.
  const same = (a: Notice, b: Notice) => a.hidden && b.hidden && a.app === b.app && a.chat === b.chat;
  const lines = of.filter((n, i) => !n.hidden || of.findIndex((x) => same(x, n)) === i).slice(0, MOST)
    .map((n) => (n.hidden ? { many: of.filter((x) => same(x, n)).length, say: `${n.app ? `${n.app}: ` : ''}${secret(n.app, of.filter((x) => same(x, n)).length, n.chat)}` } : { many: 1, say: line(n) }));
  const more = of.length - lines.reduce((sum, l) => sum + l.many, 0);
  const count = of.length === 1 ? `One ${what}.` : `${of.length} ${what}s.`;
  return [count, ...lines.map((l) => l.say), more > 0 ? `And ${more} more. Say an app or a name to hear those.` : ''].filter(Boolean).join(' ');
}

const OFF = 'Allow Ultron on the page I opened, then ask me again. Android calls it notification access. I read them only when you ask, and no AI sees them.';
const WAIT = 60_000;
const YES = /^(?:yes|yeah|yep|sure|ok|okay|send|send it|yes send it|go ahead|हाँ|हां|भेजो|haan|sim|sí)$/;
const NO = /^(?:no|nope|cancel|stop|don t(?: send(?: it)?)?|do not send(?: it)?|नहीं|नही|nahi|nahin|não)$/;
/** The reply that waits for your yes. */
let waiting: { key: string; to: string; text: string; until: number } | null = null;
export const replyWaits = (): boolean => !!waiting;
/** "Stop" and "cancel" silence Ultron before anything else hears them: they are a no as well. */
export const dropReply = (): void => void (waiting = null);

async function notices(): Promise<Notice[] | string> {
  for (let i = 0; ; i++) {
    const got = await invoke<{ state: string; items: Notice[] }>('plugin:ultronnotice|list');
    if (got.state === 'ready') return got.items;
    if (got.state === 'old') return 'This phone’s Android is too old for that.';
    if (got.state === 'off') {
      await invoke('plugin:ultronnotice|allow').catch(() => undefined);
      return OFF;
    }
    // Allowed, and Android is still connecting it.
    if (i >= 5) return 'Android hasn’t given me your notifications yet. Try again in a moment.';
    await new Promise((r) => setTimeout(r, 500));
  }
}

/** Your yes or no to a reply, or null when none waits. Anything else you say drops it. */
async function decide(said: string): Promise<string | null> {
  const r = waiting;
  waiting = null;
  if (!r) return null;
  const word = plain(said.replace(START, '').replace(END, ''));
  if (NO.test(word)) return 'Not sent.';
  if (!YES.test(word)) return null;
  if (Date.now() > r.until) return 'That was a while ago, so I didn’t send it. Tell me the reply again.';
  return invoke('plugin:ultronnotice|reply', { key: r.key, text: r.text }).then(
    () => `Sent to ${r.to}.`,
    () => `I couldn't send it: the message from ${r.to} is no longer in your notifications.`,
  );
}

/** Does it: what Ultron says, or null when it was about something else. */
export async function noticeCommand(said: string, linked = false): Promise<string | null> {
  const decided = await decide(said);
  if (decided) return decided;
  const ask = noticeAsk(said, linked);
  if (!ask) return null;
  const got = await notices().catch(() => null);
  if (!got || typeof got === 'string') return got;
  if (ask.do === 'read') return readOut(got, ask);
  const from = got.filter((n) => n.canReply && !n.code && !n.hidden && isOf(n, ask.to));
  if (!from.length) return `I can only answer a message that is still in your notifications, and I see none from ${ask.to}.${couldBe(got)}`;
  const people = [...new Set(from.map((n) => n.who))];
  if (people.length > 1) return `Which one: ${people.slice(0, 4).join(', or ')}? Say the reply again with the full name.`;
  const n = from[0];
  waiting = { key: n.key, to: n.who, text: ask.text, until: Date.now() + WAIT };
  return `To ${n.who}${n.app ? ` on ${n.app}` : ''}: “${ask.text}” Shall I send it?`;
}
