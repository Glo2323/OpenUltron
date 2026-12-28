/**
 * Notifications for the web app on a phone (Web Push). The PC sends them through the browser's
 * own push service, when a prompt from this phone ends or a reminder is due while the app is
 * not on screen. Nothing is asked or loaded until you switch them on.
 */
import { authHeaders } from './api';

export type PushInfo = {
  phones: number;
  show_text: boolean; // what Ultron says may stand on the lock screen
  last: { sent?: number; failed?: number };
};

/** An iPhone has Web Push only in the app on its home screen. */
export const pushSupported = (): boolean => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

async function api<T>(path: string, body?: object): Promise<T> {
  const r = await fetch(`/v1/ultron/push${path}`, {
    method: body ? 'POST' : 'GET',
    headers: authHeaders(body ? { 'Content-Type': 'application/json' } : {}),
    body: body && JSON.stringify(body),
    cache: 'no-store',
  });
  if (r.ok) return r.json();
  const { detail } = await r.json().catch(() => ({ detail: '' }));
  throw new Error(typeof detail === 'string' && detail ? detail : `Your PC refused that (${r.status}).`);
}

/** `ready` waits forever when the service worker can't install, so stop waiting at some point. */
const worker = (): Promise<ServiceWorkerRegistration> =>
  Promise.race([
    navigator.serviceWorker.ready,
    new Promise<never>((_, no) => setTimeout(() => no(new Error('The app isn’t fully installed yet. Close it, open it again and retry.')), 8000)),
  ]);

const bytes = (base64url: string): Uint8Array<ArrayBuffer> =>
  Uint8Array.from(atob(base64url.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));

export const pushInfo = (): Promise<PushInfo> => api('');
export const showText = (on: boolean): Promise<PushInfo> => api('', { show_text: on });
export const testPush = (): Promise<{ sent: number; failed: number; error?: string }> => api('/test', {});
export const isSubscribed = async (): Promise<boolean> => pushSupported() && !!(await (await worker()).pushManager.getSubscription());

/** Call it from a tap: browsers ask for permission only then. */
export async function enablePush(): Promise<PushInfo> {
  if ((await Notification.requestPermission()) !== 'granted') throw new Error('Notifications are blocked. Allow them for Ultron in your phone’s settings.');
  const { key } = await api<{ key: string }>('/key');
  const push = (await worker()).pushManager;
  await (await push.getSubscription())?.unsubscribe(); // it may belong to an old key
  const sub = await push.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(key) });
  return api('', { subscribe: sub.toJSON() });
}

export async function disablePush(): Promise<PushInfo> {
  const sub = await (await worker()).pushManager.getSubscription();
  if (!sub) return pushInfo();
  await sub.unsubscribe();
  return api('', { unsubscribe: sub.endpoint });
}
