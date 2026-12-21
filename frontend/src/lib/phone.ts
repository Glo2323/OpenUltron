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
import { authHeaders, getBase, isTauri } from './api';

export type PhoneLink = {
  address: string; // https://my-pc.tail1234.ts.net (from Settings on the PC)
  key: string; // pairing key shown on the PC
  cloudBase: string; // OpenAI-compatible endpoint for standalone mode
  cloudKey: string;
  cloudModel: string;
};

const LINK = 'ultron.phone';
const QUEUE = 'ultron.phone.queue';
const DEFAULTS: PhoneLink = {
  address: '',
  key: '',
  cloudBase: 'https://openrouter.ai/api/v1',
  cloudKey: '',
  cloudModel: 'google/gemini-2.5-flash',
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
    saved = JSON.parse(localStorage.getItem(LINK) || '{}');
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
      if (!link.address && window.location.origin.startsWith('https://')) {
        link.address = window.location.origin;
      }
      try {
        localStorage.setItem(LINK, JSON.stringify(link));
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
  localStorage.setItem(
    LINK,
    JSON.stringify({ ...l, address: l.address.trim().replace(/\/+$/, '') }),
  );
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
  const { address, key } = loadLink();
  const base = onNativePhone() ? address : '';
  let ok = false;
  if (key && (base || !onNativePhone())) {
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
  if (ok && !was) await flushQueue();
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
export async function logTurn(user: string, reply: string): Promise<void> {
  const ts = Date.now() / 1000;
  const from = onPhone() ? 'phone' : 'pc';
  const id = () => `${from}-${crypto.randomUUID()}`;
  const entries: HistoryEntry[] = [
    { id: id(), ts, role: 'user', text: user, from },
    { id: id(), ts: ts + 0.001, role: 'ultron', text: reply, from },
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
