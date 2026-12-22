/**
 * Browser push notifications for the paired phone.
 *
 * The PC is the push sender: it generates VAPID keys once and talks directly
 * to the browser's free push service (no paid gateway, no account). The PWA
 * asks iOS/Android for permission, subscribes, and sends that subscription to
 * Ultron over the same paired, same-origin API. Ultron pushes a notification
 * when a phone prompt finishes while the app is not in the foreground.
 */
import { authHeaders } from './api';
import { hub, isSynced, onPhone } from './phone';

export type PushStatus = {
  supported: boolean;
  permission: NotificationPermission | 'unsupported';
  subscribed: boolean;
};

function supported(): boolean {
  return (
    typeof navigator !== 'undefined' &&
    'serviceWorker' in navigator &&
    'PushManager' in window &&
    'Notification' in window
  );
}

function urlBase64ToArrayBuffer(value: string): ArrayBuffer {
  const base64 = value.replace(/-/g, '+').replace(/_/g, '/');
  const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
  const raw = atob(padded);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes.buffer;
}

async function api(path: string, init: RequestInit = {}): Promise<Response> {
  return fetch(`${hub()}${path}`, {
    ...init,
    headers: { ...authHeaders(), ...(init.headers || {}) },
    cache: 'no-store',
  });
}

async function registration(): Promise<ServiceWorkerRegistration | null> {
  if (!supported()) return null;
  let reg = await navigator.serviceWorker.getRegistration();
  if (!reg) reg = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
  // `ready` waits for an *active* worker forever if installation failed (for
  // example a precached file was refused). Fail visibly instead of hanging on
  // "Working…" so the problem can be diagnosed.
  await Promise.race([
    navigator.serviceWorker.ready,
    new Promise<never>((_, reject) =>
      setTimeout(() => reject(new Error('Service worker did not become ready')), 8000),
    ),
  ]);
  return reg;
}

/** Leave a trace on the PC so a failed setup can be diagnosed from here. */
async function step(name: string, detail = ''): Promise<void> {
  await api('/v1/ultron/push/step', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ step: name, detail }),
  }).catch(() => undefined);
}

export async function pushStatus(): Promise<PushStatus> {
  if (!supported()) {
    return { supported: false, permission: 'unsupported', subscribed: false };
  }
  const reg = await registration();
  const sub = await reg?.pushManager.getSubscription();
  return {
    supported: true,
    permission: Notification.permission,
    subscribed: !!sub,
  };
}

/**
 * Turn notifications on for this phone. Must be called from a tap (browsers
 * only grant Notification permission from a user gesture).
 */
export async function enablePush(): Promise<PushStatus> {
  try {
    await step('enable:start');
    const reg = await registration();
    if (!reg) throw new Error('This browser does not support push notifications.');
    await step('enable:worker-ready');
    const permission = await Notification.requestPermission();
    await step('enable:permission', permission);
    if (permission !== 'granted') throw new Error('Notification permission was not granted.');
    const keyResponse = await api('/v1/ultron/push/key');
    await step('enable:key', String(keyResponse.status));
    if (!keyResponse.ok) throw new Error('Could not get the notification key from the PC.');
    const { key } = (await keyResponse.json()) as { key: string };
    let sub = await reg.pushManager.getSubscription();
    if (!sub) {
      sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToArrayBuffer(key),
      });
    }
    await step('enable:subscribed', sub.endpoint.slice(0, 60));
    const saved = await api('/v1/ultron/push/subscribe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ subscription: sub.toJSON() }),
    });
    await step('enable:saved', String(saved.status));
    if (!saved.ok) throw new Error('The PC did not accept the notification subscription.');
    return pushStatus();
  } catch (e) {
    await step('enable:error', (e as Error).message);
    throw e;
  }
}

/** Turn notifications off on this phone and remove them from the PC. */
export async function disablePush(): Promise<PushStatus> {
  const reg = await registration();
  const sub = await reg?.pushManager.getSubscription();
  if (sub) {
    await api('/v1/ultron/push/unsubscribe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ endpoint: sub.endpoint }),
    }).catch(() => undefined);
    await sub.unsubscribe().catch(() => undefined);
  }
  return pushStatus();
}

export type PushResult = {
  sent: number;
  failed: number;
  removed: number;
  subscriptions: number;
};

/** Send a test push and report what actually happened, not just that the PC answered. */
/** How many devices the PC has registered, plus the last push it attempted. */
export async function serverPushStatus(): Promise<{ devices: number; last?: PushResult & { title?: string } } | null> {
  const r = await api('/v1/ultron/push/status');
  return r.ok ? await r.json() : null;
}

export async function testPush(): Promise<PushResult | null> {
  await step('test:start');
  const r = await api('/v1/ultron/push/test', { method: 'POST' });
  await step('test:result', String(r.status));
  return r.ok ? ((await r.json()) as PushResult) : null;
}

/** Only the paired PWA can receive these; the desktop HUD needs no toggle. */
export const pushAvailable = (): boolean => onPhone() && isSynced();
