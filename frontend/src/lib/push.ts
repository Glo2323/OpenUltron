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
  return navigator.serviceWorker.ready;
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
  const reg = await registration();
  if (!reg) throw new Error('This browser does not support push notifications.');
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') throw new Error('Notification permission was not granted.');
  const keyResponse = await api('/v1/ultron/push/key');
  if (!keyResponse.ok) throw new Error('Could not get the notification key from the PC.');
  const { key } = (await keyResponse.json()) as { key: string };
  let sub = await reg.pushManager.getSubscription();
  if (!sub) {
    sub = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToArrayBuffer(key),
    });
  }
  const saved = await api('/v1/ultron/push/subscribe', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ subscription: sub.toJSON() }),
  });
  if (!saved.ok) throw new Error('The PC did not accept the notification subscription.');
  return pushStatus();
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

export async function testPush(): Promise<boolean> {
  const r = await api('/v1/ultron/push/test', { method: 'POST' });
  return r.ok;
}

/** Only the paired PWA can receive these; the desktop HUD needs no toggle. */
export const pushAvailable = (): boolean => onPhone() && isSynced();
