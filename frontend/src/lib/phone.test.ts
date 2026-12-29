import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cameraCommand, askedLook, isBlack, lookCommand, shownLook, withImage } from './phone';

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

describe('lookCommand', () => {
  it.each([
    ['Switch to humanoid.', 'humanoid'],
    ['Ultron, can you switch to your humanoid form?', 'humanoid'],
    ['change to human version please', 'humanoid'],
    ['go back to humanoid', 'humanoid'],
    ['turn on the hologram', 'humanoid'],
    ['Turn into your humanoid version now', 'humanoid'],
    ['I want you to transform into a humanoid', 'humanoid'],
    ['switch from the orb to humanoid', 'humanoid'],
    ['humanoid', 'humanoid'],
    ['switch from humanoid to orb', 'orb'],
    ['back to the orb', 'orb'],
    ['turn off the humanoid', 'orb'],
    ['exit sentinel mode', 'orb'],
    // what speech recognition made of "orb mode" on a real phone
    ['turn on OB mode', 'orb'],
    ['Turn on orb mode.', 'orb'],
    ['OB mode', 'orb'],
    ['give me the orbmode back', 'orb'],
    ['or mode', 'orb'],
    ['switch to all mode', 'orb'],
    ['go back to orbs', 'orb'],
    ['go back to OB', 'orb'],
    ['orb mode kar do', 'orb'],
    ['orb mode on karo', 'orb'],
    ['ऑर्ब मोड चालू करो', 'orb'],
    ['humanoid mode kar do', 'humanoid'],
    ['human ID mode', 'humanoid'],
    ['turn on android mode', 'humanoid'],
    ['ह्यूमनॉइड मोड', 'humanoid'],
  ])('%s -> %s', (said, want) => expect(lookCommand(said)).toBe(want));

  it.each(['are you a humanoid', 'what is the orb', 'search for humanoid robots', 'open the camera', 'are you human', 'close it', 'turn off the lights', 'dark mode', 'turn on silent mode', 'airplane mode', 'all of it', 'or something else', 'go back to all songs', 'turn on battery saver mode', 'और बताओ', 'open Android settings'])(
    'leaves other requests alone: %s',
    (said) => expect(lookCommand(said)).toBeNull(),
  );
});

it('reads the look the AI chose', () => {
  expect(askedLook('[look:orb]')).toBe('orb');
  expect(askedLook('Of course. [Look: Humanoid]')).toBe('humanoid');
  expect(askedLook('Back to the red orb.')).toBe('orb'); // said without the tag, so nothing had changed
  expect(askedLook('Switching to my humanoid form.')).toBe('humanoid');
  expect(askedLook('Take a look: orb weavers are spiders.')).toBeNull();
  expect(askedLook('I can go back to the orb if you like.')).toBeNull();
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

// ------------------------------------------------------- the web app on a phone
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1';
const ANDROID = 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/130.0 Mobile Safari/537.36';
const MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15';
const WINDOWS = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36';

describe('on each device', () => {
  const PC = 'https://pc.tail1234.ts.net';
  const asked = vi.fn<typeof fetch>();
  const device = async (userAgent: string, o: { app?: boolean; touch?: number; hash?: string } = {}) => {
    const replaceState = vi.fn();
    vi.stubGlobal('navigator', { userAgent, maxTouchPoints: o.touch ?? 0 });
    vi.stubGlobal('window', {
      ...(o.app ? { __TAURI_INTERNALS__: {} } : {}),
      location: { pathname: '/ultron', search: '', hash: o.hash ?? '' },
      history: { replaceState },
    });
    return { ...(await import('./phone')), replaceState };
  };

  beforeEach(() => {
    vi.resetModules();
    const kept = new Map<string, string>();
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => kept.get(k) ?? null,
      setItem: (k: string, v: string) => void kept.set(k, v),
      removeItem: (k: string) => void kept.delete(k),
    });
    asked.mockReset().mockImplementation(async () => new Response('{}'));
    vi.stubGlobal('fetch', asked);
  });
  afterEach(() => void vi.unstubAllGlobals());

  it.each([
    ['iPhone', IPHONE, {}, 'web'],
    ['Android browser', ANDROID, {}, 'web'],
    ['iPad, which says it is a Mac', MAC, { touch: 5 }, 'web'],
    ['Android app', ANDROID, { app: true }, 'native'],
    ['Mac', MAC, {}, 'pc'],
    ['Windows', WINDOWS, {}, 'pc'],
    ['Windows with a touch screen', WINDOWS, { touch: 10 }, 'pc'],
    ['Windows desktop app', WINDOWS, { app: true }, 'pc'],
  ])('%s', async (_, ua, o, is) => {
    const p = await device(ua, o);
    expect([p.onWebPhone(), p.onNativePhone(), p.onPhone()]).toEqual([is === 'web', is === 'native', is !== 'pc']);
  });

  it('never tells the PC that a phone’s microphone is the HUD listening', async () => {
    expect((await device(WINDOWS)).hudListening(true)).toBe(1);
    expect((await device(WINDOWS)).hudListening(false)).toBe(0);
    for (const ua of [IPHONE, ANDROID]) expect((await device(ua)).hudListening(true)).toBe(0);
  });

  it('keeps the key from a setup link and clears the address bar', async () => {
    const p = await device(IPHONE, { hash: '#pair=secret%2Bkey' });
    expect(p.setupLink(PC, 'secret+key')).toBe(`${PC}/ultron#pair=secret%2Bkey`);
    expect(p.loadLink().key).toBe('secret+key');
    expect(p.replaceState).toHaveBeenCalledWith(null, '', '/ultron');
    window.location.hash = '';
    expect(p.loadLink().key).toBe('secret+key');
  });

  it('takes no key from the address bar on a PC', async () => {
    const p = await device(WINDOWS, { hash: '#pair=secret' });
    expect(p.loadLink().key).toBe('');
    expect(p.replaceState).not.toHaveBeenCalled();
  });

  it('web app: asks its own origin, and copies the PC’s AI keys for when the PC is away', async () => {
    const p = await device(IPHONE);
    expect(await p.checkLink()).toBe(false);
    expect(asked).not.toHaveBeenCalled(); // no key yet
    p.saveLink({ ...p.loadLink(), key: 'pair-key' });
    expect(await p.checkLink()).toBe(true);
    expect(p.hub()).toBe('');
    expect(asked.mock.calls.map(([url]) => url)).toEqual(['/v1/ultron/phone', '/v1/ultron/phone/keys']);
    expect(asked.mock.calls[0][1]?.headers).toEqual({ 'X-Ultron-Phone': 'pair-key' });
  });

  it('web app: leaves the PC alone when you chose standalone, until you open its link again', async () => {
    const p = await device(IPHONE);
    p.saveLink({ ...p.loadLink(), key: 'pair-key', standalone: true });
    expect(await p.checkLink()).toBe(false);
    expect(asked).not.toHaveBeenCalled();
    window.location.hash = '#pair=new-key';
    expect(p.loadLink()).toMatchObject({ key: 'new-key', standalone: false });
  });

  it('makes no setup link before the PC has an address', async () => {
    const p = await device(WINDOWS);
    expect(p.setupLink(`${PC}/`, 'k')).toBe(`${PC}/ultron#pair=k`);
    expect(p.setupLink('', 'k')).toBe('');
    expect(p.setupLink(PC, '')).toBe('');
  });

  it('desktop app: calls Tauri’s local API, the browser its own origin', async () => {
    expect((await device(WINDOWS, { app: true })).hub()).toBe('http://127.0.0.1:8000');
    vi.resetModules();
    expect((await device(WINDOWS)).hub()).toBe('');
    vi.resetModules();
    expect((await device(ANDROID, { app: true })).hub()).toBe(''); // not linked yet
  });

  it('Android app: asks the saved address', async () => {
    const p = await device(ANDROID, { app: true });
    p.saveLink({ ...p.loadLink(), address: `${PC}/`, key: 'pair-key' });
    expect(await p.checkLink()).toBe(true);
    expect(p.hub()).toBe(PC);
    expect(asked.mock.calls[0][0]).toBe(`${PC}/v1/ultron/phone`);
  });
});
