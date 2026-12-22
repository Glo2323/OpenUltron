/**
 * The instant commands (commands.ts) on an iPhone. A web app may not set alarms, change the
 * volume or skip a song, so these use what Apple offers instead: links that open an app, the
 * phone and flashlight where Safari allows it, and Apple's own Shortcuts for the rest. Each
 * shortcut is one you add yourself (Settings > iPhone shortcuts); nothing runs without it.
 *
 * Ultron can't see whether another app did what it was asked, so it never says it was done.
 */
import type { Command } from './commands';
import { isSynced, onApple } from './phone';

/** said: Ultron's words. tap: a button that does it; iPhones open other apps only from a tap. */
export type Did = { said: string; tap?: { label: string; href: string } };

// ------------------------------------------------------------------ shortcuts
/** name: must match in the Shortcuts app. steps: how to make it, with Apple's names for the actions. */
export const SHORTCUTS = {
  timer: { name: 'Ultron Timer', steps: 'Start Timer. Tap the number and choose Shortcut Input, then set the unit to seconds.' },
  alarm: { name: 'Ultron Alarm', steps: 'Create Alarm. Tap the time and choose Shortcut Input.' },
  volume: { name: 'Ultron Volume', steps: 'Set Volume. Tap the percentage and choose Shortcut Input.' },
  playpause: { name: 'Ultron Play Pause', steps: 'Play/Pause.' },
  next: { name: 'Ultron Next', steps: 'Skip Forward.' },
  previous: { name: 'Ultron Previous', steps: 'Skip Back.' },
  torchon: { name: 'Ultron Light On', steps: 'Set Flashlight, and choose On.' },
  torchoff: { name: 'Ultron Light Off', steps: 'Set Flashlight, and choose Off.' },
  battery: { name: 'Ultron Battery', steps: 'Get Battery Level, then Speak Text.' },
} as const;
export type Shortcut = keyof typeof SHORTCUTS;
export const NEW_SHORTCUT = 'shortcuts://create-shortcut';

const ADDED = 'ultron.phone.shortcuts';
export function addedShortcuts(): Shortcut[] {
  try {
    const kept = JSON.parse(localStorage.getItem(ADDED) || '[]');
    return Array.isArray(kept) ? kept.filter((x): x is Shortcut => Object.keys(SHORTCUTS).includes(x)) : [];
  } catch {
    return [];
  }
}
export function markShortcut(s: Shortcut, on: boolean): Shortcut[] {
  const next = [...addedShortcuts().filter((x) => x !== s), ...(on ? [s] : [])];
  localStorage.setItem(ADDED, JSON.stringify(next));
  return next;
}
/** Apple's documented address for running a shortcut with a text. */
export const shortcutUrl = (s: Shortcut, text = ''): string =>
  `shortcuts://run-shortcut?name=${encodeURIComponent(SHORTCUTS[s].name)}${text ? `&input=text&text=${encodeURIComponent(text)}` : ''}`;

/** Through the shortcut when you added it, or a sentence that says what is missing. */
function viaShortcut(s: Shortcut, said: string, text = ''): Did {
  if (!onApple()) return { said: 'A web app can’t do that on this phone. The Ultron app for Android can.' };
  if (addedShortcuts().includes(s)) return { said, tap: { label: `Run ${SHORTCUTS[s].name}`, href: shortcutUrl(s, text) } };
  return { said: `An iPhone lets me do that only through a shortcut. Add “${SHORTCUTS[s].name}” once: Settings, iPhone shortcuts.` };
}

// ----------------------------------------------------------- timers in the app
export type Reminder = { id: string; at: number; text: string };
const REMINDERS = 'ultron.phone.reminders';
export function reminders(): Reminder[] {
  try {
    const kept = JSON.parse(localStorage.getItem(REMINDERS) || '[]');
    return Array.isArray(kept) ? kept.filter((r) => typeof r?.at === 'number' && typeof r?.text === 'string') : [];
  } catch {
    return [];
  }
}
function remember(at: number, text: string): void {
  const next = [...reminders(), { id: crypto.randomUUID(), at, text }].slice(-50);
  localStorage.setItem(REMINDERS, JSON.stringify(next));
}
/** What is due, taken off the list. Late ones say so: iOS stops a web app that isn't open. */
export function dueReminders(now = Date.now()): string[] {
  const all = reminders();
  const due = all.filter((r) => r.at <= now);
  if (!due.length) return [];
  localStorage.setItem(REMINDERS, JSON.stringify(all.filter((r) => r.at > now)));
  return due.map((r) =>
    now - r.at < 60_000 ? r.text : `This was due at ${clock(new Date(r.at))}, while I was closed. ${r.text}`,
  );
}

const clock = (d: Date): string => {
  const h = d.getHours();
  return `${h % 12 || 12}:${String(d.getMinutes()).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`;
};
const span = (s: number): string =>
  ([[Math.floor(s / 3600), 'hour'], [Math.floor(s / 60) % 60, 'minute'], [s % 60, 'second']] as const)
    .filter(([n]) => n)
    .map(([n, unit]) => `${n} ${unit}${n === 1 ? '' : 's'}`)
    .join(' ');

function next(hour: number, minute: number, now: Date): Date {
  const at = new Date(now);
  at.setHours(hour, minute, 0, 0);
  if (at <= now) at.setDate(at.getDate() + 1);
  return at;
}

/** Timers, alarms and reminders. Null when linked and without the shortcut: the PC's reminders reach a closed phone. */
function ring(at: Date, words: string, kind: 'timer' | 'alarm', seconds: number): Did | null {
  const hasShortcut = onApple() && addedShortcuts().includes(kind);
  if (!hasShortcut && isSynced()) return null;
  const when = seconds ? `in ${span(seconds)}` : `at ${clock(at)}`;
  if (hasShortcut) {
    // The clock app rings but can't show your words, so Ultron keeps them for when you come back.
    if (words) remember(at.getTime(), `Reminder: ${words}.`);
    const text = kind === 'timer' ? String(seconds) : `${at.getHours()}:${String(at.getMinutes()).padStart(2, '0')}`;
    const said = `Asking your clock app to ring ${when}${words ? `, for: ${words}` : ''}. Check that it’s there.`;
    return { said, tap: { label: `Run ${SHORTCUTS[kind].name}`, href: shortcutUrl(kind, text) } };
  }
  remember(at.getTime(), words ? `Reminder: ${words}.` : seconds ? `Your timer for ${span(seconds)} is done.` : `It’s ${clock(at)}. This is your alarm.`);
  const more = onApple() ? ` For one that always rings, add “${SHORTCUTS[kind].name}” in Settings, iPhone shortcuts.` : '';
  return { said: `I’ll tell you ${when}${words ? `: ${words}` : ''}, but only while I’m open on the screen.${more}` };
}

// ----------------------------------------------------------------------- apps
/** Web addresses that open the app when it is installed, and the site when it isn't. */
const APPS: Record<string, string> = {
  whatsapp: 'https://api.whatsapp.com/send', youtube: 'https://www.youtube.com/', 'youtube music': 'https://music.youtube.com/', spotify: 'https://open.spotify.com/',
  instagram: 'https://www.instagram.com/', facebook: 'https://www.facebook.com/', x: 'https://x.com/', twitter: 'https://x.com/', tiktok: 'https://www.tiktok.com/',
  reddit: 'https://www.reddit.com/', linkedin: 'https://www.linkedin.com/', telegram: 'https://t.me/', discord: 'https://discord.com/app', netflix: 'https://www.netflix.com/',
  amazon: 'https://www.amazon.com/', gmail: 'https://mail.google.com/', 'google maps': 'https://www.google.com/maps', 'google calendar': 'https://calendar.google.com/',
  'google drive': 'https://drive.google.com/', github: 'https://github.com/', wikipedia: 'https://www.wikipedia.org/', google: 'https://www.google.com/',
};
/** Apple's own, by its documented links. */
const APPLE_APPS: Record<string, string> = {
  maps: 'https://maps.apple.com/', 'apple maps': 'https://maps.apple.com/', music: 'https://music.apple.com/', 'apple music': 'https://music.apple.com/',
  podcasts: 'https://podcasts.apple.com/', 'app store': 'https://apps.apple.com/', messages: 'sms:', mail: 'mailto:', shortcuts: 'shortcuts://',
};
const title = (s: string): string => s.replace(/(^|\s)\p{L}/gu, (c) => c.toUpperCase());

function open(name: string): Did | null {
  const want = name.trim().toLowerCase();
  const href = (onApple() && APPLE_APPS[want]) || APPS[want];
  return href ? { said: `Opening ${title(want)}.`, tap: { label: `Open ${title(want)}`, href } } : null;
}

// ----------------------------------------------------------------- flashlight
type TorchTrack = MediaTrackConstraintSet & { torch?: boolean };
let light: MediaStream | null = null;
const lightOff = () => (light?.getTracks().forEach((t) => t.stop()), (light = null));

/** Newer iPhones let a page light the back camera's lamp while it holds the camera. False when this one doesn't. */
async function torch(on: boolean): Promise<boolean> {
  if (!on) {
    const was = !!light;
    lightOff();
    return was;
  }
  if (light) return true;
  let stream: MediaStream | null = null;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { exact: 'environment' } }, audio: false });
    const track = stream.getVideoTracks()[0];
    if (!(track.getCapabilities?.() as { torch?: boolean } | undefined)?.torch) throw new Error('no torch');
    await track.applyConstraints({ advanced: [{ torch: true } as TorchTrack] });
    light = stream;
    return true;
  } catch {
    stream?.getTracks().forEach((t) => t.stop());
    return false;
  }
}

async function battery(): Promise<Did> {
  const get = (navigator as Navigator & { getBattery?: () => Promise<{ level: number; charging: boolean }> }).getBattery;
  if (!get) return viaShortcut('battery', 'Your shortcut will say it.');
  const b = await get.call(navigator);
  return { said: `Your battery is at ${Math.round(b.level * 100)} percent${b.charging ? ', and charging' : ''}.` };
}

/** Does it, or says plainly what stands in the way. Null: the sentence is for the AI. */
export async function webCommand(c: Command, now = new Date()): Promise<Did | null> {
  const text = c.text ?? '';
  switch (c.action) {
    case 'toofar':
      return isSynced() ? null : { said: 'I can set reminders up to 24 hours ahead for now.' };
    case 'open':
      return open(text);
    case 'call':
      return /^\+?\d{3,15}$/.test(text) ? { said: 'Press call when you’re ready.', tap: { label: `Call ${text}`, href: `tel:${text}` } } : null;
    case 'playthis':
      return text ? { said: `Here is ${text} on YouTube.`, tap: { label: 'Open YouTube', href: `https://www.youtube.com/results?search_query=${encodeURIComponent(text.slice(0, 100))}` } } : null;
    case 'settings':
      return { said: 'A web app can’t open your phone’s settings. Please open the Settings app yourself.' };
    case 'timer':
    case 'remindin':
      return c.number ? ring(new Date(now.getTime() + c.number * 1000), text, 'timer', c.number) : null;
    case 'alarm':
    case 'remindat':
      return c.hour === undefined || c.minute === undefined ? null : ring(next(c.hour, c.minute, now), text, 'alarm', 0);
    case 'pause':
    case 'play':
      return viaShortcut('playpause', c.action === 'play' ? 'Asking your music to play.' : 'Asking your music to pause.');
    case 'next':
      return viaShortcut('next', 'Asking for the next one.');
    case 'previous':
      return viaShortcut('previous', 'Asking for the one before.');
    case 'volume':
      return viaShortcut('volume', `Asking for volume ${c.number} percent.`, String(c.number ?? 0));
    case 'louder':
    case 'quieter':
      return { said: 'Use the buttons on the side, or give me a number, like “volume 40”.' };
    case 'torch': {
      const on = c.number === 1;
      if (await torch(on)) return { said: on ? 'Flashlight on, while I stay open.' : 'Flashlight off.' };
      return viaShortcut(on ? 'torchon' : 'torchoff', `Asking for the flashlight ${on ? 'on' : 'off'}.`);
    }
    case 'battery':
      return battery();
    default:
      return null;
  }
}

/** Opens it at once if you have just tapped or typed; after speech iOS wants the button. */
export function tryOpen(href: string): void {
  if (!(navigator as Navigator & { userActivation?: { isActive: boolean } }).userActivation?.isActive) return;
  if (href.startsWith('https://')) window.open(href, '_blank', 'noopener');
  else window.location.href = href;
}
