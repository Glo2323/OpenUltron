/**
 * A phone's link to the desktop Ultron.
 *
 * Native Android shell: synced mode uses the saved Tailscale address and
 * pairing key, so the phone uses the PC's brain, tools, voice and history.
 * Standalone mode talks to a cloud model with the user's own key and queues
 * chat lines to upload on the next sync.
 *
 * Installable web app (Android and iPhone): the page is served by the PC over
 * Tailscale HTTPS, so API calls stay same-origin. The pairing key is required
 * on every API request; the key arrives in the setup link's URL fragment (never
 * sent in request logs), is saved locally, and is stripped from the address bar.
 *
 * The browser HUD uses same-origin API calls. The desktop app uses Tauri's
 * local API base because its asset origin is separate from the backend.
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

/** Pure UA check so Android, iPhone and iPad (desktop-mode UA) all get the phone UI. */
export function isPhoneDevice(
  userAgent = '',
  platform = '',
  maxTouchPoints = 0,
): boolean {
  return (
    /Android|iPhone|iPad|iPod/i.test(userAgent) ||
    (platform === 'MacIntel' && maxTouchPoints > 1)
  );
}

/** True inside the unfinished native Android shell, false in a phone browser. */
export const onNativePhone = (): boolean =>
  isTauri() &&
  typeof navigator !== 'undefined' &&
  isPhoneDevice(navigator.userAgent, navigator.platform, navigator.maxTouchPoints);

/** True for both the native shell and the installable Android/iPhone web app. */
export const onPhone = (): boolean =>
  typeof navigator !== 'undefined' &&
  isPhoneDevice(navigator.userAgent, navigator.platform, navigator.maxTouchPoints);

/** The installable web app in a phone's browser or on its Home Screen: Ultron on an iPhone. */
export const onWebPhone = (): boolean => onPhone() && !onNativePhone();

/** iPhone or iPad, whose words and limits differ from Android's. */
export const onApple = (): boolean =>
  onWebPhone() && (/iPhone|iPad|iPod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1));

/** Opened from the iPhone's Home Screen, where Safari has no working speech recognition. */
export const onAppleHomeScreen = (): boolean => onApple() && (navigator as Navigator & { standalone?: boolean }).standalone === true;

/** The PC this phone belongs to. The web app only ever talks to the PC that serves it. */
export const pcAddress = (l: PhoneLink): string => (onWebPhone() ? window.location.origin : l.address);
/** Set up before: the first screen needn't ask. */
export const knowsPc = (l: PhoneLink): boolean => !!(onWebPhone() ? l.key : l.address);
export const isPaired = (l: PhoneLink): boolean => !!(l.key && pcAddress(l));

/** Read a pairing key from the URL fragment: #pair=<key>. */
export function pairingHashKey(hash: string): string {
  const raw = hash.replace(/^#/, '');
  if (!raw) return '';
  return new URLSearchParams(raw).get('pair')?.trim() || '';
}

/** Build the setup link shown on the PC. The fragment is not sent to the server. */
export function setupLink(address: string, key: string): string {
  const base = address.trim().replace(/\/+$/, '');
  return base && key ? `${base}/ultron#pair=${encodeURIComponent(key)}` : '';
}

export function loadLink(): PhoneLink {
  let saved: Partial<PhoneLink> = {};
  try {
    const raw = JSON.parse(localStorage.getItem(LINK) || '{}') as Partial<PhoneLink>;
    saved = useVault() ? { ...raw, ...getLinkSecrets() } : raw;
  } catch {
    saved = {};
  }
  const link = { ...DEFAULTS, ...saved };

  // A web-app setup link carries the key after '#', which browsers never send
  // to the server. Keep it only on the phone and remove it from the address bar.
  if (onPhone() && !onNativePhone() && typeof window !== 'undefined') {
    const key = pairingHashKey(window.location.hash);
    if (key) {
      link.key = key;
      link.standalone = false; // opening the PC's link means: use the PC
      if (!link.address && window.location.origin.startsWith('https://')) {
        link.address = window.location.origin;
      }
      try {
        saveLink(link);
      } catch {
        /* private mode: the key still works for this visit */
      }
      window.history.replaceState(
        null,
        '',
        `${window.location.pathname}${window.location.search}`,
      );
    }
  }
  return link;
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

/** Prefix for Ultron API calls: Tauri's local API, the paired PC on native
 * phone, and same-origin for browser HUDs. */
export const hub = (): string => {
  if (onNativePhone()) return synced ? loadLink().address : '';
  return isTauri() ? getBase() : '';
};

/** Is the PC reachable right now? Updates hub(). On sync, uploads queued chat. */
export async function checkLink(): Promise<boolean> {
  if (!onPhone()) return true;
  const { address, key, standalone, paid } = loadLink();
  const safeAddress = parseTailnetAddress(address);
  // The installable web app is served by the PC, so it calls the same origin;
  // only the native shell needs the saved Tailscale address.
  const base = onNativePhone() ? safeAddress : '';
  let ok = false;
  if (key && !standalone && (base || !onNativePhone())) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 3000);
    try {
      const r = await fetch(`${base}/v1/ultron/phone`, {
        headers: { ...authHeaders(), 'X-Ultron-Phone': key },
        cache: 'no-store',
        signal: ctrl.signal,
      });
      ok = r.ok;
    } catch {
      ok = false;
    } finally {
      clearTimeout(timer);
    }
  }
  const was = synced;
  synced = ok;
  // The web app's base is '' (same origin), saved address or not.
  if (ok && !was) await Promise.all([flushQueue(), copyPcKeys(base ?? '', key, !!paid)]);
  return ok;
}

// ------------------------------------------------------------- shared history
export type HistoryEntry = {
  id: string;
  ts: number;
  role: 'user' | 'ultron';
  text: string;
  from?: string;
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
  if (q.length && (await postHistory(q, authHeaders()))) {
    localStorage.removeItem(QUEUE);
  }
}

/** Store one exchange in the shared history (or queue it until the PC is back). */
export async function logTurn(user: string, reply: string, turn = ''): Promise<void> {
  const ts = Date.now() / 1000;
  const from = onPhone() ? 'phone' : 'pc';
  // A turn the PC finished on its own is stored there under the same ids, so it is kept once.
  const id = (who: string) => `${from}-${turn ? `${turn}-${who}` : crypto.randomUUID()}`;
  const entries: HistoryEntry[] = [
    { id: id('u'), ts, role: 'user', text: user, from },
    { id: id('r'), ts: ts + 0.001, role: 'ultron', text: reply, from },
  ];
  if (isSynced() && (await postHistory(entries, authHeaders()))) return;
  if (onPhone()) {
    localStorage.setItem(
      QUEUE,
      JSON.stringify([...readQueue(), ...entries].slice(-400)),
    );
  }
}

export async function fetchHistory(limit = 30): Promise<HistoryEntry[]> {
  if (!isSynced()) return readQueue().slice(-limit);
  try {
    const r = await fetch(`${hub()}/v1/ultron/history?limit=${limit}`, {
      headers: authHeaders(),
    });
    return r.ok ? ((await r.json()).entries as HistoryEntry[]) : [];
  } catch {
    return [];
  }
}

// -------------------------------------------- native Android speech in and out
// Kept as dynamic imports so the installable browser app does not download the
// Tauri runtime just to render a text box. Android's WebView has no Web Speech
// API, so the native shell's VoicePlugin uses the phone's own recognizer and TTS.

async function nativeInvoke<T>(
  command: string,
  args: Record<string, unknown> = {},
): Promise<T> {
  const { invoke } = await import('@tauri-apps/api/core');
  return invoke<T>(command, args);
}

/** Listen for one sentence. Resolves '' on silence or no match. */
export async function listenOnce(lang: string): Promise<string> {
  if (!onNativePhone()) return '';
  const r = await nativeInvoke<{ text?: string }>('plugin:ultronvoice|listen', {
    lang,
  });
  return r?.text ?? '';
}

export async function speakNative(text: string, lang: string): Promise<void> {
  if (!onNativePhone()) return;
  try {
    await nativeInvoke('plugin:ultronvoice|speak', { text, lang });
  } catch {
    // Fall back to the browser voice if the native plugin is unavailable.
    if (!('speechSynthesis' in window)) return;
    const u = new SpeechSynthesisUtterance(text);
    u.lang = lang;
    speechSynthesis.speak(u);
  }
}

export function stopNative(): void {
  if (!onNativePhone()) return;
  void nativeInvoke('plugin:ultronvoice|stop').catch(() => undefined);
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
