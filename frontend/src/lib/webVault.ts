/**
 * The iPhone web app's answer to the Android Keystore: secrets are encrypted with an
 * AES-256-GCM key that the browser keeps in IndexedDB and never hands out (non-extractable),
 * so neither the pairing key nor an AI key lies in storage as plain text.
 *
 * It protects what is stored. Code running inside the app itself can still ask the browser to
 * decrypt, as on any web page.
 */
const DB = 'ultron-vault';
const STORE = 'kv';
const PATIENCE = 3000; // iOS sometimes never answers an IndexedDB open: don't hang the app on it

export const webVaultPossible = (): boolean => typeof indexedDB !== 'undefined' && !!globalThis.crypto?.subtle;

const soon = <T>(work: Promise<T>): Promise<T> => {
  let timer: ReturnType<typeof setTimeout>;
  return Promise.race([
    work,
    new Promise<never>((_, no) => (timer = setTimeout(() => no(new Error('Storage did not answer')), PATIENCE))),
  ]).finally(() => clearTimeout(timer));
};

const done = <T>(r: IDBRequest<T>): Promise<T> =>
  new Promise((ok, no) => {
    r.onsuccess = () => ok(r.result);
    r.onerror = () => no(r.error);
  });

async function withStore<T>(mode: IDBTransactionMode, act: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const open = indexedDB.open(DB, 1);
  open.onupgradeneeded = () => void open.result.createObjectStore(STORE);
  const db = await done(open);
  try {
    const tx = db.transaction(STORE, mode);
    const saved = new Promise<void>((ok, no) => {
      tx.oncomplete = () => ok();
      tx.onerror = tx.onabort = () => no(tx.error);
    });
    const out = await done(act(tx.objectStore(STORE)));
    await saved; // a write counts once it is on disk
    return out;
  } finally {
    db.close();
  }
}

type Sealed = { iv: Uint8Array<ArrayBuffer>; ct: ArrayBuffer };

async function vaultKey(): Promise<CryptoKey> {
  const kept = await withStore<CryptoKey | undefined>('readonly', (s) => s.get('key'));
  if (kept) return kept;
  const key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
  await withStore('readwrite', (s) => s.put(key, 'key'));
  return key;
}

/** What was stored, '' when nothing was. Rejects when it can't be read. */
export const webVaultGet = (): Promise<string> =>
  soon(
    (async () => {
      const sealed = await withStore<Sealed | undefined>('readonly', (s) => s.get('data'));
      if (!sealed) return '';
      return new TextDecoder().decode(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: sealed.iv }, await vaultKey(), sealed.ct));
    })(),
  );

export const webVaultSet = (data: string): Promise<void> =>
  soon(
    (async () => {
      if (!data) return void (await withStore('readwrite', (s) => s.delete('data')));
      const iv = crypto.getRandomValues(new Uint8Array(12));
      const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, await vaultKey(), new TextEncoder().encode(data));
      await withStore('readwrite', (s) => s.put({ iv, ct } satisfies Sealed, 'data'));
    })(),
  );
