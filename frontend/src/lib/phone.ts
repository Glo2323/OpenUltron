/**
 * A phone's link to the desktop Ultron: the Android app, or the web app the PC serves.
 *
 * Native Android shell: synced mode uses the saved Tailscale address and
 * pairing key, so the phone uses the PC's brain, tools, voice and history.
 * Standalone mode talks to a cloud model with the user's own key and queues
 * chat lines to upload on the next sync.
 *
 * The web app (an iPhone, or any phone's browser) is served by the PC at its Tailscale
 * address, so its calls are same-origin. It needs the pairing key on every API request; the
 * key arrives after the '#' of the setup link, which browsers never send. Without the PC it
 * answers with your own AI keys, like the Android app.
 *
 * On the PC none of this applies: the browser HUD calls its own origin, and the desktop app
 * calls Tauri's local API, because its pages come from somewhere else than the server.
 */
import { invoke } from '@tauri-apps/api/core';
import { authHeaders, getBase, isTauri } from './api';
import { copyPcKeys, type Paid, type Provider } from './brain';
import { parseTailnetAddress } from './qr';
import { getLinkSecrets, LINK_SECRET_KEYS, saveLinkSecrets, useVault, type LinkSecrets } from './vault';

export type PhoneLink = {
  address: string; // https://my-pc.tail1234.ts.net (from Settings on the PC)
  key: string; // pairing key shown on the PC
  cloudBase: string; // OpenAI-compatible endpoint for standalone mode
  cloudKey: string;
  cloudModel: string;
  standalone: boolean; // chosen in Settings: never use the PC
  nvidia: string; // free keys, added in the setup screen (lib/brain.ts)
  openrouter: string;
  google: string;
  claude: string;
  openai: string;
  paid: Paid | ''; // the one paid AI you switched on, if any
  off: Provider[]; // free ones you switched off
  gemmaFirst: boolean;
};

const LINK = 'ultron.phone';
const QUEUE = 'ultron.phone.queue';
const DEFAULTS: PhoneLink = {
  address: '',
  key: '',
  cloudBase: 'https://openrouter.ai/api/v1',
  cloudKey: '',
  cloudModel: 'google/gemini-2.5-flash',
  standalone: false,
  nvidia: '',
  openrouter: '',
  google: '',
  claude: '',
  openai: '',
  paid: '',
  off: [],
  gemmaFirst: false,
};

/** An iPad asks for desktop pages and says it is a Mac; no Mac has a touch screen. */
export const isPhoneDevice = (userAgent: string, maxTouchPoints = 0): boolean =>
  /Android|iPhone|iPad|iPod/i.test(userAgent) || (/Macintosh/.test(userAgent) && maxTouchPoints > 1);

/** The Android app, with its own voice, commands, Pilot and brains. */
export const onNativePhone = (): boolean => isTauri() && /Android/i.test(navigator.userAgent);
/** The web app in a phone's browser or on its home screen: Ultron on an iPhone. */
export const onWebPhone = (): boolean =>
  !isTauri() && typeof navigator !== 'undefined' && isPhoneDevice(navigator.userAgent, navigator.maxTouchPoints);
export const onPhone = (): boolean => onNativePhone() || onWebPhone();
/** iPhone or iPad, whose words and limits differ from Android's. */
export const onApple = (): boolean => onWebPhone() && !/Android/i.test(navigator.userAgent);
/** Opened from the iPhone's Home Screen, where Safari has no working speech recognition. */
export const onAppleHomeScreen = (): boolean => onApple() && (navigator as Navigator & { standalone?: boolean }).standalone === true;
/**
 * What the HUD tells the PC about its microphone. "1" makes the desktop app rest its own mic and
 * leave reminders to the HUD, so a phone never says it: its microphone isn't the PC's.
 */
export const hudListening = (mic: boolean): 0 | 1 => (mic && !onWebPhone() ? 1 : 0);

/** The PC this phone belongs to. The web app only ever talks to the PC that serves it. */
export const pcAddress = (l: PhoneLink): string => (onWebPhone() ? window.location.origin : l.address);
/** Set up before: the first screen needn't ask. */
export const knowsPc = (l: PhoneLink): boolean => !!(onWebPhone() ? l.key : l.address);
export const isPaired = (l: PhoneLink): boolean => !!(l.key && pcAddress(l));

/** What the web app opens to pair, '' until there is an address. Browsers never send what follows the '#'. */
export function setupLink(address: string, key: string): string {
  const base = address.trim().replace(/\/+$/, '');
  return base && key ? `${base}/ultron#pair=${encodeURIComponent(key)}` : '';
}

/** Web app: keep the key from a setup link, and take it out of the address bar. */
function keyFromSetupLink(link: PhoneLink): PhoneLink {
  const key = new URLSearchParams(window.location.hash.slice(1)).get('pair')?.trim();
  if (!key) return link;
  const address = link.address || (window.location.origin?.startsWith('https://') ? window.location.origin : '');
  const paired = { ...link, key, address, standalone: false }; // opening the PC's link means: use the PC
  try {
    saveLink(paired);
  } catch {
    /* private mode: the key still works for this visit */
  }
  window.history.replaceState(null, '', window.location.pathname + window.location.search);
  return paired;
}

export function loadLink(): PhoneLink {
  let link = DEFAULTS;
  try {
    const raw = JSON.parse(localStorage.getItem(LINK) || '{}') as Partial<PhoneLink>;
    link = useVault() ? { ...DEFAULTS, ...raw, ...getLinkSecrets() } : { ...DEFAULTS, ...raw };
  } catch {
    /* nothing saved, or not readable */
  }
  return onWebPhone() ? keyFromSetupLink(link) : link;
}

export function saveLink(l: PhoneLink): void {
  const cleanAddress = l.address.trim().replace(/\/+$/, '');
  const full = { ...l, address: cleanAddress };
  if (useVault()) {
    const publicPart: Record<string, unknown> = { ...full };
    const secrets: LinkSecrets = {};
    for (const k of LINK_SECRET_KEYS) {
      if (l[k]) secrets[k] = l[k];
      delete publicPart[k];
    }
    void saveLinkSecrets(secrets, publicPart, full);
    return;
  }
  localStorage.setItem(LINK, JSON.stringify(full));
}

let synced = false;
export const isSynced = (): boolean => !onPhone() || synced;

/** Prefix for Ultron API calls: '' in a browser, Tauri's local API in the desktop app, the PC's address in the synced Android app. */
export const hub = (): string => {
  if (onNativePhone()) return synced ? loadLink().address : '';
  return isTauri() ? getBase() : '';
};

/** Is the PC reachable right now? Updates hub(). On sync, uploads queued chat. */
export async function checkLink(): Promise<boolean> {
  if (!onPhone()) return true;
  const { address, key, standalone, paid } = loadLink();
  const web = onWebPhone();
  const safeAddress = parseTailnetAddress(address);
  const base = web ? '' : (safeAddress ?? ''); // the web app is served by the PC: same origin
  let ok = false;
  if (key && !standalone && (web || safeAddress)) {
    try {
      const r = await fetch(`${base}/v1/ultron/phone`, {
        headers: { 'X-Ultron-Phone': key },
        cache: 'no-store',
        signal: AbortSignal.timeout(3000),
      });
      ok = r.ok;
    } catch {
      ok = false;
    }
  }
  const was = synced;
  synced = ok;
  if (ok && !was) await Promise.all([flushQueue(), copyPcKeys(base, key, !!paid)]);
  return ok;
}

// ------------------------------------------------------------- shared history
export type HistoryEntry = {
  id: string;
  ts: number;
  role: 'user' | 'ultron';
  text: string;
  from?: string;
  /** 'event': he said it on his own. Shown, but never sent to a model. */
  kind?: string;
};

function readQueue(): HistoryEntry[] {
  try {
    return JSON.parse(localStorage.getItem(QUEUE) || '[]');
  } catch {
    return [];
  }
}

async function postHistory(
  entries: HistoryEntry[],
  headers: Record<string, string>,
): Promise<boolean> {
  try {
    const r = await fetch(`${hub()}/v1/ultron/history`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...headers },
      body: JSON.stringify({ entries }),
    });
    return r.ok;
  } catch {
    return false;
  }
}

async function flushQueue(): Promise<void> {
  const q = readQueue();
  if (q.length && (await postHistory(q, authHeaders()))) localStorage.removeItem(QUEUE);
}

/** Store one exchange in the shared history (or queue it until the PC is back). */
export async function logTurn(user: string, reply: string, turn = ''): Promise<void> {
  const ts = Date.now() / 1000;
  const from = onPhone() ? 'phone' : 'pc';
  // What the PC finished on its own is stored there under the same ids, so it is kept once.
  const id = (end: string) => `${from}-${turn ? `${turn}-${end}` : crypto.randomUUID()}`;
  const entries: HistoryEntry[] = [
    { id: id('u'), ts, role: 'user', text: user, from },
    { id: id('r'), ts: ts + 0.001, role: 'ultron', text: reply, from },
  ];
  if (isSynced() && (await postHistory(entries, authHeaders()))) return;
  if (onPhone()) localStorage.setItem(QUEUE, JSON.stringify([...readQueue(), ...entries].slice(-400)));
}

export async function fetchHistory(limit = 30): Promise<HistoryEntry[]> {
  if (!isSynced()) return readQueue().slice(-limit);
  try {
    const r = await fetch(`${hub()}/v1/ultron/history?limit=${limit}`, { headers: authHeaders() });
    return r.ok ? (((await r.json()).entries as HistoryEntry[] | undefined) ?? []) : [];
  } catch {
    return [];
  }
}

// ------------------------------------------------- Android speech in and out
// Android's WebView has no Web Speech API, so the app's VoicePlugin (Kotlin)
// uses the phone's own recognizer and text-to-speech.

/** Listen for one sentence. Resolves '' on silence or no match. */
export async function listenOnce(lang: string): Promise<string> {
  const r = await invoke<{ text?: string }>('plugin:ultronvoice|listen', { lang });
  return r?.text ?? '';
}

export async function speakNative(text: string, lang: string, male: boolean, rate: number): Promise<void> {
  await invoke('plugin:ultronvoice|speak', { text, lang, male, rate });
}

export function stopNative(): void {
  void invoke('plugin:ultronvoice|stop').catch(() => undefined);
}

/** The text of a QR code in the camera's picture, or ''. Only the middle square is read. */
export async function readQr(v: HTMLVideoElement): Promise<string> {
  const side = Math.min(v.videoWidth, v.videoHeight);
  if (!side) return '';
  const n = Math.min(side, 720);
  const c = document.createElement('canvas');
  c.width = c.height = n;
  const g = c.getContext('2d', { willReadFrequently: true })!;
  g.drawImage(v, (v.videoWidth - side) / 2, (v.videoHeight - side) / 2, side, side, 0, 0, n, n);
  const px = g.getImageData(0, 0, n, n).data;
  // Safari has no QR reader of its own: this one is loaded when the scanner opens.
  if (onWebPhone()) return (await import('jsqr')).default(px, n, n, { inversionAttempts: 'dontInvert' })?.data ?? '';
  let gray = '';
  for (let i = 0; i < px.length; i += 4) gray += String.fromCharCode((px[i] * 77 + px[i + 1] * 150 + px[i + 2] * 29) >> 8);
  const r = await invoke<{ text?: string }>('plugin:ultronvoice|qr', { gray: btoa(gray), width: n });
  return r?.text ?? '';
}

// ------------------------------------------------------------------- cameras
export type Cam = 'back' | 'front' | 'both';

/** "open the front camera", "use both cameras", "flip the camera", "exit vision": which one, or null. */
export function cameraCommand(said: string, now: Cam): Cam | 'on' | 'off' | null {
  const s = said
    .toLowerCase()
    .replace(/[^a-z ]/g, ' ')
    .replace(/\b(ultron|please|the|my|to|mode|now)\b/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  if (/^(exit|close|stop|end|turn off) (vision|cameras?)$/.test(s)) return 'off';
  if (/^(flip|switch|change) cameras?$/.test(s)) return now === 'back' ? 'front' : 'back';
  const m = s.match(/^(?:(?:open|start|turn on|switch|use|show) )?(back|rear|front|selfie|both|dual) cameras?$/);
  if (m) return /front|selfie/.test(m[1]) ? 'front' : /both|dual/.test(m[1]) ? 'both' : 'back';
  return /^((open|start|turn on) (vision|camera)|vision)$/.test(s) ? 'on' : null;
}

/** "switch to humanoid", "can you change to your human form", "back to the orb": which look, or null. */
export function lookCommand(said: string): 'orb' | 'humanoid' | null {
  const s = said
    .toLowerCase()
    .replace(/ऑर्ब|ओर्ब|और्ब|(ऑब|ओब|और|ऑफ)(?= मोड)/g, 'orb')
    .replace(/ह्यू?मै?नॉ?[^ ]*ड|होलोग्राम|इंसान(?= मोड)/g, 'humanoid')
    .replace(/मोड/g, 'mode')
    .replace(/[^a-z ]/g, ' ')
    .replace(/\b(orb|ob|humanoid)mode\b/g, '$1 mode')
    .replace(/\b(do|kar do|karo|kar|de do|ho jao|ban ?jao|jao|me|mein|main) *$/, '') // "orb mode kar do"
    .replace(/\b(humanoids|hologram|sentinel|human (oid|void|id|form|version|mode|look|avatar)|(humanity|humane|human eyed|android) (mode|form|look))\b/g, 'humanoid')
    // Speech recognition writes "orb" as one of these. Only before "mode", where they mean nothing else.
    .replace(/\b(orbs|ob|o b|obi|obe|or|ore|oar|arb|orp|aub|aur|org|orbit|off|of|all|op|herb|web|ball) (mode|mod|mood|form|look)\b/g, 'orb')
    .replace(/\bback to (the )?(orbs|ob|o b|obe|arb|orp|orbit)\b/g, 'orb')
    .replace(/^\s*((ultron|please|hey|ok|okay) )*((can|could|will|would) you )?/, '');
  // A short request that names the look. Questions and jobs about it go to the AI.
  if (s.length > 70 || !/\b(humanoid|orb)\b/.test(s)) return null;
  if (/\b(what|why|how|who|when|is|are|does|do|did|explain|tell|about|search|find|play|message|send|call|write|draw|picture|photo|video|buy|remind|remember|news|google|youtube|open the camera)\b/.test(s)) return null;
  return /\borb\b(?!.*humanoid)|\b(off|close|stop|exit|quit|leave|disable|hide|remove)\b/.test(s) ? 'orb' : 'humanoid';
}

/** The AI answers with this when it understood a wish for another look that lookCommand missed. Now and then it copies our own words from the talk so far: they count too, or it would claim a switch that didn't happen. */
export const askedLook = (reply: string): 'orb' | 'humanoid' | null => {
  const m = reply.match(/\[look: ?(orb|humanoid)\]|^\W*(?:back to the (?:red |neural )?(orb)|switching to my (humanoid) form)\b/i);
  return m ? ((m[1] ?? m[2] ?? m[3]).toLowerCase() as 'orb' | 'humanoid') : null;
};
export const LOOK_SAID = { orb: 'Back to the orb.', humanoid: 'Switching to my humanoid form.' };

type Msg = { role: string; content: string };
/** Standalone phone: put the camera picture into the last question (OpenAI image format). */
export function withImage(messages: Msg[], image: string | null): object[] {
  if (!image || !messages.length) return messages;
  const last = messages[messages.length - 1];
  const text =
    `${last.content}\n\n(This picture is what my phone camera sees right now. Answer from it. Name things exactly, ` +
    'read any text, and say so if you cannot tell. If two pictures are side by side, they are my back and front cameras.)';
  return [...messages.slice(0, -1), { role: last.role, content: [{ type: 'text', text }, { type: 'image_url', image_url: { url: image } }] }];
}

/** A camera that has just opened sends black pictures first. */
export function isBlack(px: Uint8ClampedArray): boolean {
  for (let i = 0; i < px.length; i += 4) if (px[i] + px[i + 1] + px[i + 2] > 36) return false;
  return true;
}

/** What the phone draws: the humanoid only once it can be seen, and never over the camera's buttons. */
export const shownLook = (look: 'orb' | 'humanoid', ready: boolean, camera: boolean): 'orb' | 'humanoid' =>
  look === 'humanoid' && ready && !camera ? 'humanoid' : 'orb';
