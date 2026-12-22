/**
 * Encrypted storage bridge for phones: keeps AI keys and the PC pairing key in
 * Android Keystore (AES-256-GCM via BrainPlugin.kt), or on the iPhone web app under a
 * browser-held key (webVault.ts), instead of plain text in localStorage, while keeping
 * synchronous reads via an in-memory cache hydrated at startup. On the PC browser,
 * localStorage behavior stays unchanged so existing flows work without Tauri.
 */
import { invoke } from '@tauri-apps/api/core';
import { webVaultGet, webVaultPossible, webVaultSet } from './webVault';

export const LINK_STORAGE = 'ultron.phone';
export const PC_KEYS_STORAGE = 'ultron.phone.pckeys';
export const LINK_SECRET_KEYS = ['key', 'nvidia', 'openrouter', 'google', 'claude', 'openai', 'cloudKey'] as const;
export type LinkSecretKey = (typeof LINK_SECRET_KEYS)[number];
export type LinkSecrets = Partial<Record<LinkSecretKey, string>>;

export type VaultPcKeys = {
  nvidia?: string;
  openrouter?: string;
  google?: string;
  claude?: string;
  openai?: string;
  other?: { base: string; key: string; model: string };
  paid_available?: string[];
};

type VaultPayload = {
  linkSecrets?: LinkSecrets;
  pcKeys?: VaultPcKeys;
};

export const onPhoneApp = (): boolean =>
  typeof window !== 'undefined' &&
  !!(window as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ &&
  typeof navigator !== 'undefined' &&
  /Android/i.test(navigator.userAgent);

let cache: { linkSecrets: LinkSecrets; pcKeys: VaultPcKeys } = { linkSecrets: {}, pcKeys: {} };
let keystoreWritable = true;
let secretsTouched = false;
let pcKeysTouched = false;
let writeChain: Promise<void> = Promise.resolve();

// The web app's vault counts only once it has been read: until then localStorage is used.
let webReady = false;

export const useVault = (): boolean => (onPhoneApp() || webReady) && keystoreWritable;

function hasAnyValue(o: Record<string, unknown>): boolean {
  return Object.values(o).some((v) => (Array.isArray(v) ? v.length > 0 : !!v));
}

function persistVault(): Promise<void> {
  const empty = !hasAnyValue(cache.linkSecrets) && !hasAnyValue(cache.pcKeys);
  const data = empty ? '' : JSON.stringify(cache);
  const next = writeChain
    .catch(() => undefined)
    .then(() => (webReady ? webVaultSet(data) : invoke('plugin:ultronbrain|vaultset', { data }).then(() => undefined)));
  writeChain = next.catch(() => undefined);
  return next;
}

function safeParse<T extends object>(raw: string | null): Partial<T> {
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as Partial<T>) : {};
  } catch {
    return {};
  }
}

/**
 * Hydrate in-memory secrets from the phone's vault and migrate any legacy plaintext keys out of
 * localStorage. *web*: this is the phone web app (main.tsx says so, before anything is drawn).
 */
export async function hydrateVault(web = false): Promise<void> {
  if (webReady || (!onPhoneApp() && !(web && webVaultPossible()))) return;
  let fromVault: VaultPayload = {};
  try {
    const data = onPhoneApp() ? (await invoke<{ data?: string }>('plugin:ultronbrain|vaultget'))?.data : await webVaultGet();
    fromVault = safeParse<VaultPayload>(data ?? '');
    webReady = !onPhoneApp();
  } catch {
    if (!onPhoneApp()) return; // storage is blocked or broken: stay with localStorage, and touch nothing
    fromVault = {};
  }

  let legacyLinkRaw: Record<string, unknown> = {};
  let hasLegacyLinkSecrets = false;
  const legacyLinkSecrets: LinkSecrets = {};
  let legacyPcKeys: VaultPcKeys = {};
  let hasLegacyPcKeys = false;

  if (typeof localStorage !== 'undefined') {
    legacyLinkRaw = safeParse<Record<string, unknown>>(localStorage.getItem(LINK_STORAGE));
    for (const k of LINK_SECRET_KEYS) {
      const val = legacyLinkRaw[k];
      if (typeof val === 'string' && val) {
        legacyLinkSecrets[k] = val;
        hasLegacyLinkSecrets = true;
      }
      delete legacyLinkRaw[k];
    }
    const rawPc = localStorage.getItem(PC_KEYS_STORAGE);
    if (rawPc) {
      legacyPcKeys = safeParse<VaultPcKeys>(rawPc) as VaultPcKeys;
      hasLegacyPcKeys = true;
    }
  }

  // On the web app a plain entry was written after the vault last failed, so it is the newer one.
  const merge = <T extends object>(plain: T, kept: T | undefined): T => (webReady ? { ...kept, ...plain } : { ...plain, ...kept });
  if (!secretsTouched) cache.linkSecrets = merge(legacyLinkSecrets, fromVault.linkSecrets);
  if (!pcKeysTouched) cache.pcKeys = merge(legacyPcKeys, fromVault.pcKeys);

  if (hasLegacyLinkSecrets || hasLegacyPcKeys) {
    try {
      await persistVault();
      if (typeof localStorage !== 'undefined') {
        if (hasLegacyLinkSecrets) localStorage.setItem(LINK_STORAGE, JSON.stringify(legacyLinkRaw));
        if (hasLegacyPcKeys) localStorage.removeItem(PC_KEYS_STORAGE);
      }
    } catch {
      // Keystore write failed: keep the legacy plain entries in localStorage and fall back to it.
      keystoreWritable = false;
    }
  }
}

export function getLinkSecrets(): LinkSecrets {
  if (useVault()) return { ...cache.linkSecrets };
  if (typeof localStorage === 'undefined') return {};
  const parsed = safeParse<Record<string, unknown>>(localStorage.getItem(LINK_STORAGE));
  const out: LinkSecrets = {};
  for (const k of LINK_SECRET_KEYS) {
    const val = parsed[k];
    if (typeof val === 'string' && val) out[k] = val;
  }
  return out;
}

export async function saveLinkSecrets(
  secrets: LinkSecrets,
  publicPart?: Record<string, unknown>,
  fullFallback?: Record<string, unknown>,
): Promise<void> {
  if (!useVault()) {
    if (fullFallback && typeof localStorage !== 'undefined') localStorage.setItem(LINK_STORAGE, JSON.stringify(fullFallback));
    return;
  }
  secretsTouched = true;
  cache.linkSecrets = { ...secrets };
  if (publicPart && typeof localStorage !== 'undefined') {
    const existing = safeParse<Record<string, unknown>>(localStorage.getItem(LINK_STORAGE));
    const legacy: Record<string, unknown> = {};
    for (const k of LINK_SECRET_KEYS) if (typeof existing[k] === 'string' && existing[k]) legacy[k] = existing[k];
    // Preserve any unmigrated plaintext secrets in localStorage until persistVault() resolves.
    localStorage.setItem(LINK_STORAGE, JSON.stringify({ ...publicPart, ...legacy }));
  }
  try {
    await persistVault();
    if (publicPart && typeof localStorage !== 'undefined') localStorage.setItem(LINK_STORAGE, JSON.stringify(publicPart));
  } catch {
    keystoreWritable = false;
    if (fullFallback && typeof localStorage !== 'undefined') localStorage.setItem(LINK_STORAGE, JSON.stringify(fullFallback));
  }
}

export function getPhonePairKey(): string {
  if (useVault()) return cache.linkSecrets.key || '';
  if (typeof localStorage === 'undefined') return '';
  return safeParse<{ key?: string }>(localStorage.getItem(LINK_STORAGE)).key || '';
}

export function readVaultPcKeys(): VaultPcKeys {
  if (useVault()) return { ...cache.pcKeys };
  if (typeof localStorage === 'undefined') return {};
  return safeParse<VaultPcKeys>(localStorage.getItem(PC_KEYS_STORAGE)) as VaultPcKeys;
}

export async function writeVaultPcKeys(pc: VaultPcKeys): Promise<void> {
  if (!useVault()) {
    if (typeof localStorage !== 'undefined') localStorage.setItem(PC_KEYS_STORAGE, JSON.stringify(pc));
    return;
  }
  pcKeysTouched = true;
  cache.pcKeys = { ...pc };
  try {
    await persistVault();
    try {
      if (typeof localStorage !== 'undefined') localStorage.removeItem(PC_KEYS_STORAGE);
    } catch {
      /* ignore */
    }
  } catch {
    keystoreWritable = false;
    if (typeof localStorage !== 'undefined') localStorage.setItem(PC_KEYS_STORAGE, JSON.stringify(pc));
  }
}

export async function clearVaultPcKeys(): Promise<void> {
  if (!useVault()) {
    if (typeof localStorage !== 'undefined') localStorage.removeItem(PC_KEYS_STORAGE);
    return;
  }
  pcKeysTouched = true;
  cache.pcKeys = {};
  try {
    await persistVault();
  } catch {
    keystoreWritable = false;
  } finally {
    try {
      if (typeof localStorage !== 'undefined') localStorage.removeItem(PC_KEYS_STORAGE);
    } catch {
      /* ignore */
    }
  }
}

/** Test helper: clear in-memory vault cache between unit tests. */
export function resetVaultCache(): void {
  cache = { linkSecrets: {}, pcKeys: {} };
  keystoreWritable = true;
  webReady = false;
  secretsTouched = false;
  pcKeysTouched = false;
  writeChain = Promise.resolve();
}
