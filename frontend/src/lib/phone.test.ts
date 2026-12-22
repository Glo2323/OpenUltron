import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cameraCommand, isBlack, shownLook, withImage } from './phone';

describe('cameraCommand', () => {
  it.each([
    ['Ultron, open the front camera.', 'front'],
    ['switch to the rear camera', 'back'],
    ['use both cameras', 'both'],
    ['vision mode', 'on'],
    ['Open the camera please', 'on'],
    ['exit vision mode', 'off'],
    ['turn off the camera', 'off'],
  ])('%s -> %s', (said, want) => expect(cameraCommand(said, 'back')).toBe(want));

  it('flips from the camera in use', () => {
    expect(cameraCommand('flip the camera', 'back')).toBe('front');
    expect(cameraCommand('switch camera', 'front')).toBe('back');
  });

  it.each(['what is in front of the camera', 'which camera should I buy', 'close the door', 'is my vision bad'])(
    'leaves a real question alone: %s',
    (said) => expect(cameraCommand(said, 'back')).toBeNull(),
  );
});

describe('withImage', () => {
  const msgs = [
    { role: 'system', content: 's' },
    { role: 'user', content: 'What is this?' },
  ];
  it('adds the picture to the last question only, without changing the history', () => {
    const out = withImage(msgs, 'data:image/jpeg;base64,x') as { content: unknown }[];
    expect(out[0]).toBe(msgs[0]);
    expect(out[1].content).toMatchObject([{ type: 'text' }, { type: 'image_url', image_url: { url: 'data:image/jpeg;base64,x' } }]);
    expect(msgs[1].content).toBe('What is this?');
  });
  it('sends plain text without a picture', () => expect(withImage(msgs, null)).toBe(msgs));
});

const px = (...rgb: number[]) => new Uint8ClampedArray([5, 4, 6, 255, ...rgb, 255]);

it('knows a camera that is still black from a dark scene', () => {
  expect(isBlack(px(0, 0, 0))).toBe(true);
  expect(isBlack(px(40, 22, 12))).toBe(false); // dark wood
});

it('draws the orb until the humanoid can be seen, and in the camera view', () => {
  expect(shownLook('humanoid', false, false)).toBe('orb');
  expect(shownLook('humanoid', true, false)).toBe('humanoid');
  expect(shownLook('humanoid', true, true)).toBe('orb');
  expect(shownLook('orb', true, false)).toBe('orb');
});

// Minimal in-memory localStorage so the phone helpers run under node.
class MemoryStorage {
  private store = new Map<string, string>();
  getItem(k: string): string | null {
    return this.store.has(k) ? (this.store.get(k) as string) : null;
  }
  setItem(k: string, v: string): void {
    this.store.set(k, String(v));
  }
  removeItem(k: string): void {
    this.store.delete(k);
  }
  clear(): void {
    this.store.clear();
  }
}

const IPHONE_UA =
  'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const ANDROID_UA =
  'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36';
const IPAD_DESKTOP_UA =
  'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15';
const WINDOWS_UA =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36';

type BrowserWindow = {
  __TAURI_INTERNALS__?: unknown;
  location: { origin: string; pathname: string; search: string; hash: string };
  history: { replaceState: ReturnType<typeof vi.fn> };
};

function stubDevice(opts: {
  userAgent: string;
  platform?: string;
  maxTouchPoints?: number;
  native?: boolean;
  origin?: string;
  pathname?: string;
  hash?: string;
  search?: string;
}) {
  vi.stubGlobal('navigator', {
    userAgent: opts.userAgent,
    platform: opts.platform ?? '',
    maxTouchPoints: opts.maxTouchPoints ?? 0,
  });
  const win: BrowserWindow = {
    location: {
      origin: opts.origin ?? 'https://pc.tail1234.ts.net',
      pathname: opts.pathname ?? '/ultron',
      search: opts.search ?? '',
      hash: opts.hash ?? '',
    },
    history: { replaceState: vi.fn() },
  };
  if (opts.native) win.__TAURI_INTERNALS__ = {};
  vi.stubGlobal('window', win);
  return win;
}

async function freshPhone() {
  return await import('./phone');
}

beforeEach(() => {
  vi.resetModules();
  vi.stubGlobal('localStorage', new MemoryStorage());
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('isPhoneDevice', () => {
  it('recognises Android, iPhone and iPad (including iPad desktop UA)', async () => {
    const { isPhoneDevice } = await freshPhone();
    expect(isPhoneDevice(ANDROID_UA)).toBe(true);
    expect(isPhoneDevice(IPHONE_UA)).toBe(true);
    expect(isPhoneDevice('Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X)', 'iPad', 5)).toBe(true);
    expect(isPhoneDevice(IPAD_DESKTOP_UA, 'MacIntel', 5)).toBe(true);
  });

  it('leaves desktops and touchless Macs on the full desktop UI', async () => {
    const { isPhoneDevice } = await freshPhone();
    expect(isPhoneDevice(WINDOWS_UA, 'Win32', 0)).toBe(false);
    expect(isPhoneDevice(IPAD_DESKTOP_UA, 'MacIntel', 0)).toBe(false);
    expect(isPhoneDevice('', '', 0)).toBe(false);
  });

  it('separates the installable web app from the native Android shell', async () => {
    stubDevice({ userAgent: IPHONE_UA });
    let phone = await freshPhone();
    expect(phone.onPhone()).toBe(true);
    expect(phone.onNativePhone()).toBe(false);

    vi.resetModules();
    stubDevice({ userAgent: ANDROID_UA, native: true });
    phone = await freshPhone();
    expect(phone.onPhone()).toBe(true);
    expect(phone.onNativePhone()).toBe(true);
  });
});

describe('pairing links', () => {
  it('reads the pairing key from a URL fragment', async () => {
    const { pairingHashKey } = await freshPhone();
    expect(pairingHashKey('#pair=abc%2B123')).toBe('abc+123');
    expect(pairingHashKey('#x=1&pair=  secret  ')).toBe('secret');
    expect(pairingHashKey('pair=raw')).toBe('raw');
    expect(pairingHashKey('#other=1')).toBe('');
    expect(pairingHashKey('')).toBe('');
  });

  it('builds a setup link with the key only after #', async () => {
    const { setupLink } = await freshPhone();
    expect(setupLink('https://pc.tail1234.ts.net/', 'a b+c')).toBe(
      'https://pc.tail1234.ts.net/ultron#pair=a%20b%2Bc',
    );
    expect(setupLink('', 'key')).toBe('');
    expect(setupLink('https://pc.tail1234.ts.net', '')).toBe('');
  });

  it('consumes a setup link on the web app, saves the key and strips the hash', async () => {
    const win = stubDevice({ userAgent: IPHONE_UA, hash: '#pair=secret%2Bkey' });
    const { loadLink } = await freshPhone();
    const link = loadLink();

    expect(link.key).toBe('secret+key');
    expect(link.address).toBe('https://pc.tail1234.ts.net');
    expect(JSON.parse(localStorage.getItem('ultron.phone') || '{}').key).toBe('secret+key');
    expect(win.history.replaceState).toHaveBeenCalledWith(null, '', '/ultron');

    // The key survives a reload after the fragment is gone.
    win.location.hash = '';
    expect(loadLink().key).toBe('secret+key');
  });

  it('does not treat a desktop hash as a phone pairing', async () => {
    const win = stubDevice({ userAgent: WINDOWS_UA, hash: '#pair=secret' });
    const { loadLink } = await freshPhone();
    expect(loadLink().key).toBe('');
    expect(localStorage.getItem('ultron.phone')).toBeNull();
    expect(win.history.replaceState).not.toHaveBeenCalled();
  });
});

describe('hub and checkLink', () => {
  it('uses same-origin API calls for the browser web app', async () => {
    stubDevice({ userAgent: IPHONE_UA });
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const phone = await freshPhone();
    phone.saveLink({
      ...phone.loadLink(),
      address: 'https://pc.tail1234.ts.net',
      key: 'pair-key',
    });

    expect(phone.hub()).toBe('');
    await expect(phone.checkLink()).resolves.toBe(true);
    expect(phone.isSynced()).toBe(true);
    expect(phone.hub()).toBe('');
    expect(fetchMock).toHaveBeenCalledWith(
      '/v1/ultron/phone',
      expect.objectContaining({
        headers: expect.objectContaining({ 'X-Ultron-Phone': 'pair-key' }),
        cache: 'no-store',
        signal: expect.any(AbortSignal),
      }),
    );
  });

  it('fails closed without a key and does not probe the PC API', async () => {
    stubDevice({ userAgent: IPHONE_UA });
    const fetchMock = vi.fn<typeof fetch>();
    vi.stubGlobal('fetch', fetchMock);
    const phone = await freshPhone();

    await expect(phone.checkLink()).resolves.toBe(false);
    expect(phone.isSynced()).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('uses the saved Tailscale address in the native Android shell', async () => {
    stubDevice({ userAgent: ANDROID_UA, native: true, origin: 'http://tauri.localhost' });
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const phone = await freshPhone();
    phone.saveLink({
      ...phone.loadLink(),
      address: 'https://pc.tail1234.ts.net/',
      key: 'pair-key',
    });

    await expect(phone.checkLink()).resolves.toBe(true);
    expect(phone.hub()).toBe('https://pc.tail1234.ts.net');
    expect(fetchMock).toHaveBeenCalledWith(
      'https://pc.tail1234.ts.net/v1/ultron/phone',
      expect.objectContaining({
        headers: expect.objectContaining({ 'X-Ultron-Phone': 'pair-key' }),
      }),
    );
  });

  it('uses the local API base in the desktop Tauri app', async () => {
    stubDevice({ userAgent: WINDOWS_UA, native: true, origin: 'http://tauri.localhost' });
    const phone = await freshPhone();

    expect(phone.hub()).toBe('http://127.0.0.1:8000');
  });

  it('does not use the desktop API base for an unpaired native phone', async () => {
    stubDevice({ userAgent: ANDROID_UA, native: true, origin: 'http://tauri.localhost' });
    const phone = await freshPhone();

    expect(phone.hub()).toBe('');
  });

  it('keeps browser desktop behaviour unchanged', async () => {
    stubDevice({ userAgent: WINDOWS_UA });
    const phone = await freshPhone();
    expect(phone.isSynced()).toBe(true);
    expect(phone.hub()).toBe('');
    await expect(phone.checkLink()).resolves.toBe(true);
  });
});
