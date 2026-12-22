/** Ultron on an iPhone (the installable web app): what stands in for Android's native code. */
import jsQR from 'jsqr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const ANDROID = 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36';
const PC = 'https://pc.tail1234.ts.net';
const KEY = 'abcdefghijklmnop_-123456';
const OR = `sk-or-${'a'.repeat(40)}`;
const GO = `AIza${'b'.repeat(35)}`;
const NV = `nvapi-${'c'.repeat(40)}`;
const NOW = new Date(2026, 2, 1, 15, 0);

/** Just enough IndexedDB for webVault.ts. Values are kept as they are, like a structured clone. */
function fakeIndexedDb(kept: Map<string, unknown>, broken = false) {
  const later = (r: { onsuccess?: () => void; onerror?: () => void }, ok = true) => queueMicrotask(() => (ok ? r.onsuccess?.() : r.onerror?.()));
  const request = (result: unknown) => {
    const r: Record<string, unknown> = { result };
    later(r);
    return r;
  };
  return {
    open() {
      const db = {
        createObjectStore() {},
        close() {},
        transaction() {
          const tx: { oncomplete?: () => void; objectStore: () => unknown } = {
            objectStore: () => ({
              get: (k: string) => request(kept.get(k)),
              put: (v: unknown, k: string) => (kept.set(k, v), request(k)),
              delete: (k: string) => (kept.delete(k), request(undefined)),
            }),
          };
          setTimeout(() => tx.oncomplete?.(), 0);
          return tx;
        },
      };
      const r: Record<string, unknown> = { result: db, error: new Error('blocked') };
      later(r, !broken);
      return r;
    },
  };
}

let win: { location: { origin: string; pathname: string; search: string; hash: string }; history: object; open: ReturnType<typeof vi.fn> };
function device(userAgent: string, more: object = {}) {
  vi.stubGlobal('navigator', { userAgent, platform: '', maxTouchPoints: 5, ...more });
  win = { location: { origin: PC, pathname: '/ultron', search: '', hash: '' }, history: { replaceState: vi.fn() }, open: vi.fn() };
  vi.stubGlobal('window', win);
}

let plain: Map<string, string>;
let idb: Map<string, unknown>;
beforeEach(() => {
  vi.resetModules();
  plain = new Map();
  idb = new Map();
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => plain.get(k) ?? null,
    setItem: (k: string, v: string) => plain.set(k, v),
    removeItem: (k: string) => plain.delete(k),
  });
  device(IPHONE);
});
afterEach(() => vi.unstubAllGlobals());

const settle = () => new Promise((r) => setTimeout(r, 30));

describe('keys on the iPhone', () => {
  it('moves plain-text keys into the encrypted vault, and finds them after a restart', async () => {
    vi.stubGlobal('indexedDB', fakeIndexedDb(idb));
    plain.set('ultron.phone', JSON.stringify({ key: KEY, google: GO, address: PC }));
    let vault = await import('./vault');
    await vault.hydrateVault(true);
    expect([...plain.values()].join()).not.toMatch(new RegExp(`${KEY}|${GO}`));
    expect((idb.get('key') as CryptoKey).extractable).toBe(false);
    expect(new TextDecoder().decode((idb.get('data') as { ct: ArrayBuffer }).ct)).not.toContain(KEY);

    vi.resetModules();
    vault = await import('./vault');
    await vault.hydrateVault(true);
    const { loadLink } = await import('./phone');
    expect(loadLink()).toMatchObject({ key: KEY, google: GO, address: PC });
    expect((await import('./api')).authHeaders()['X-Ultron-Phone']).toBe(KEY);
  });

  it('a new setup link replaces the old key and keeps the AI keys', async () => {
    vi.stubGlobal('indexedDB', fakeIndexedDb(idb));
    const vault = await import('./vault');
    await vault.hydrateVault(true);
    const { loadLink, saveLink } = await import('./phone');
    saveLink({ ...loadLink(), key: KEY, openrouter: OR, standalone: true });
    await settle();
    win.location.hash = '#pair=a-brand-new-pairing-key';
    expect(loadLink()).toMatchObject({ key: 'a-brand-new-pairing-key', openrouter: OR, standalone: false });
    await settle();
    expect([...plain.values()].join()).not.toContain('a-brand-new-pairing-key');
  });

  it('keeps working from plain storage when the vault cannot be opened', async () => {
    vi.stubGlobal('indexedDB', fakeIndexedDb(idb, true));
    plain.set('ultron.phone', JSON.stringify({ key: KEY }));
    const { hydrateVault, useVault } = await import('./vault');
    await hydrateVault(true);
    expect(useVault()).toBe(false);
    expect((await import('./phone')).loadLink().key).toBe(KEY);
  });

  it('is not used on the PC', async () => {
    vi.stubGlobal('indexedDB', fakeIndexedDb(idb));
    const { hydrateVault, useVault } = await import('./vault');
    await hydrateVault();
    expect(useVault()).toBe(false);
  });
});

describe('answering without the PC', () => {
  it('asks only the services a web app can reach', async () => {
    const { cloudNames, reachable, tryKey } = await import('./brain');
    const link = { ...(await import('./phone')).loadLink(), nvidia: NV, openrouter: OR, google: GO };
    expect(cloudNames(link, {})).toEqual(['OpenRouter', 'Google']);
    expect(cloudNames({ ...link, paid: 'other', cloudKey: 'k', cloudBase: 'https://api.example.com/v1' }, {})).toEqual(['OpenRouter', 'Google']);
    expect(reachable('not a url')).toBe(false);
    expect(await tryKey(link, 'nvidia', NV)).toMatch(/through your PC/);
  });

  it('streams an answer straight from the service, with the user’s key', async () => {
    const fetchMock = vi.fn(async (_url: string, _init: RequestInit) => new Response('data: {"choices":[{"delta":{"content":"Hello."}}]}\n\ndata: [DONE]\n'));
    vi.stubGlobal('fetch', fetchMock);
    const { answer, routes } = await import('./brain');
    const link = { ...(await import('./phone')).loadLink(), claude: `sk-ant-api03-${'d'.repeat(30)}`, paid: 'claude' as const };
    const ask = [{ role: 'user', content: 'hi' }];
    const [route] = routes(link, {}, ask, null, false);
    let said = '';
    for await (const t of answer(route, ask, null, new AbortController().signal)) said += t;
    expect(said).toBe('Hello.');
    expect(fetchMock.mock.calls[0][0]).toBe('https://api.anthropic.com/v1/chat/completions');
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({ 'anthropic-dangerous-direct-browser-access': 'true' });
  });

  it('opens key pages and pastes without native code', async () => {
    const { gemmaState, openKeyPage, pasteKey } = await import('./brain');
    await openKeyPage('google');
    expect(win.open).toHaveBeenCalledWith('https://aistudio.google.com/apikey', '_blank', 'noopener');
    await expect(pasteKey()).rejects.toThrow(/paste the key/);
    device(IPHONE, { clipboard: { readText: async () => GO } });
    expect(await pasteKey()).toBe(GO);
    expect((await gemmaState()).state).toBe('none');
  });

  it('uploads what was said without the PC even when no address was saved', async () => {
    const calls: string[] = [];
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => (calls.push(`${init?.method ?? 'GET'} ${url}`), new Response('{}')));
    plain.set('ultron.phone', JSON.stringify({ key: KEY }));
    const phone = await import('./phone');
    await phone.logTurn('hi', 'hello');
    expect(await phone.checkLink()).toBe(true);
    expect(calls).toEqual(['GET /v1/ultron/phone', 'POST /v1/ultron/history', 'GET /v1/ultron/phone/keys']);
    expect(plain.has('ultron.phone.queue')).toBe(false);
  });
});

describe('news from Wikipedia', () => {
  const PAGE = `{{Current events|year=2026|month=12|day=21|content=
'''Armed conflicts and attacks'''
*[[Some war|The war]]
**Two sides agree to a [[ceasefire]] in [[Exampleland|the north]]. [https://www.reuters.com/x (Reuters)] [https://apnews.com/y (AP)]
*A '''ferry''' sinks near [[Example Island]]. [https://www.bbc.com/z (BBC News)]
}}`;
  it('takes the items that name a source, as plain text', async () => {
    const { readCurrentEvents } = await import('./skills');
    expect(readCurrentEvents(PAGE)).toEqual(['Two sides agree to a ceasefire in the north. (Reuters)', 'A ferry sinks near Example Island. (BBC News)']);
  });
  it('answers from it, and says so when it fails', async () => {
    const { facts } = await import('./skills');
    vi.stubGlobal('fetch', async () => new Response(JSON.stringify({ parse: { wikitext: PAGE } })));
    const note = await facts('news about the ferry', new AbortController().signal);
    expect(note).toContain('ferry sinks');
    expect(note).not.toContain('ceasefire');
    vi.stubGlobal('fetch', async () => Promise.reject(new TypeError('Load failed')));
    expect(await facts('any news', new AbortController().signal)).toMatch(/couldn’t check/);
  });
});

describe('instant commands on an iPhone', () => {
  const run = async (said: string) => {
    const { parseCommand } = await import('./commands');
    const { webCommand } = await import('./webCommands');
    const c = parseCommand(said, false, NOW);
    expect(c).not.toBeNull();
    return webCommand(c!, NOW);
  };
  it.each([
    ['open WhatsApp', 'https://api.whatsapp.com/send'],
    ['open maps', 'https://maps.apple.com/'],
    ['call 98765 43210', 'tel:9876543210'],
    ['play lo-fi beats', 'https://www.youtube.com/results?search_query=lo-fi%20beats'],
  ])('%s gives a button', async (said, href) => expect((await run(said))?.tap?.href).toBe(href));

  it('leaves an app it doesn’t know to the AI', async () => expect(await run('open the door')).toBeNull());

  it.each(['volume 40', 'next song', 'pause', 'what’s my battery'.replace('’', "'"), 'turn on the flashlight'])('%s never claims to have worked without its shortcut', async (said) => {
    const did = await run(said);
    expect(did?.tap).toBeUndefined();
    expect(did?.said).toMatch(/only through a shortcut/);
  });

  it('runs the shortcut you added, with Apple’s documented address', async () => {
    const { markShortcut } = await import('./webCommands');
    markShortcut('volume', true);
    expect((await run('volume 40'))?.tap?.href).toBe('shortcuts://run-shortcut?name=Ultron%20Volume&input=text&text=40');
    markShortcut('alarm', true);
    const alarm = await run('set an alarm for 7:30 am');
    expect(alarm?.tap?.href).toBe('shortcuts://run-shortcut?name=Ultron%20Alarm&input=text&text=7%3A30');
    expect(alarm?.said).toMatch(/Check that it’s there/);
    markShortcut('volume', false);
    expect((await run('volume 40'))?.tap).toBeUndefined();
  });

  it('keeps a timer itself, says its limit, and says when it was late', async () => {
    const did = await run('remind me in 10 minutes to check the oven');
    expect(did?.said).toMatch(/in 10 minutes: check the oven, but only while I’m open/);
    const { dueReminders } = await import('./webCommands');
    const at = NOW.getTime() + 600_000;
    expect(dueReminders(at - 1)).toEqual([]);
    expect(dueReminders(at + 500)).toEqual(['Reminder: check the oven.']);
    expect(dueReminders(at + 500)).toEqual([]);
    await run('set a timer for 2 minutes');
    expect(dueReminders(NOW.getTime() + 3600_000)[0]).toMatch(/^This was due at 3:02 PM, while I was closed\. Your timer for 2 minutes is done/);
  });

  it('hands timers to the linked PC, whose reminders reach a closed phone', async () => {
    plain.set('ultron.phone', JSON.stringify({ key: KEY }));
    vi.stubGlobal('fetch', async () => new Response('{}'));
    await (await import('./phone')).checkLink();
    expect(await run('set a timer for 2 minutes')).toBeNull();
  });

  it('switches the flashlight on only where the camera offers it', async () => {
    const track = { getCapabilities: () => ({ torch: true }), applyConstraints: vi.fn(async () => undefined), stop: vi.fn() };
    const stream = { getVideoTracks: () => [track], getTracks: () => [track] };
    device(IPHONE, { mediaDevices: { getUserMedia: async () => stream } });
    expect((await run('turn on the flashlight'))?.said).toMatch(/^Flashlight on/);
    expect(track.applyConstraints).toHaveBeenCalledWith({ advanced: [{ torch: true }] });
    expect((await run('turn off the flashlight'))?.said).toBe('Flashlight off.');
    expect(track.stop).toHaveBeenCalled();
  });

  it('points an Android browser to the app instead of to Apple’s shortcuts', async () => {
    device(ANDROID);
    expect((await run('volume 40'))?.said).toMatch(/app for Android/);
  });
});

describe('pairing codes', () => {
  // Drawn by the PC (qr.ts), read by the iPhone's scanner (jsqr).
  const scan = (rows: boolean[][]): string => {
    const cell = 6;
    const n = (rows.length + 8) * cell;
    const px = new Uint8ClampedArray(n * n * 4).fill(255);
    rows.forEach((row, y) =>
      row.forEach((on, x) => {
        if (!on) return;
        for (let dy = 0; dy < cell; dy++)
          for (let dx = 0; dx < cell; dx++) px.fill(0, (((y + 4) * cell + dy) * n + (x + 4) * cell + dx) * 4, (((y + 4) * cell + dy) * n + (x + 4) * cell + dx) * 4 + 3);
      }),
    );
    return jsQR(px, n, n)?.data ?? '';
  };
  it('the iPhone reads both codes the PC shows', async () => {
    const { linkCode, qr, readLinkCode } = await import('./qr');
    const { setupLink } = await import('./phone');
    for (const code of [linkCode(PC, KEY), setupLink(PC, KEY)]) {
      const read = scan(qr(code));
      expect(read).toBe(code);
      expect(readLinkCode(read)).toEqual({ address: PC, key: KEY });
    }
    expect(readLinkCode(`https://evil.example.com/ultron#pair=${KEY}`)).toBeNull();
  });
});

describe('a prompt whose stream broke', () => {
  const reply = (state: string, text = '') => new Response(JSON.stringify({ state, text }));
  it('waits while the PC works, then gives its answer', async () => {
    const got = [reply('running', 'On'), null, reply('done', 'On it. Done.')];
    vi.stubGlobal('fetch', async () => {
      const next = got.shift();
      if (!next) throw new TypeError('Load failed');
      return next;
    });
    const { turnEnd } = await import('./turns');
    expect(await turnEnd('t', new AbortController().signal, 1)).toEqual({ state: 'done', text: 'On it. Done.' });
  });
  it('never calls it done when the PC cannot say so', async () => {
    const { turnEnd } = await import('./turns');
    vi.stubGlobal('fetch', async () => new Response('', { status: 404 }));
    expect((await turnEnd('t', new AbortController().signal, 1)).state).toBe('unknown');
    vi.stubGlobal('fetch', async () => Promise.reject(new TypeError('Load failed')));
    expect((await turnEnd('t', new AbortController().signal, 1)).state).toBe('unreachable');
  });
  it('stops asking when you move on', async () => {
    const { turnEnd } = await import('./turns');
    const stop = new AbortController();
    vi.stubGlobal('fetch', async () => reply('running'));
    setTimeout(() => stop.abort(), 20);
    await expect(turnEnd('t', stop.signal, 1)).rejects.toThrow();
  });
});

describe('the microphone on an iPhone', () => {
  it('records instead of trusting Safari once someone can write it down', async () => {
    const phone = await import('./phone');
    const { recordsOnApple } = await import('./ears');
    device(IPHONE);
    expect(recordsOnApple()).toBe(false); // Safari, alone, no key: its own recognition is all there is
    phone.saveLink({ ...phone.loadLink(), google: GO });
    expect(recordsOnApple()).toBe(true);
    device(ANDROID);
    expect(recordsOnApple()).toBe(false);
    device(IPHONE, { standalone: true });
    phone.saveLink({ ...phone.loadLink(), google: '' });
    expect(recordsOnApple()).toBe(true);
  });
  it('replaces an audio context that iOS never wakes', async () => {
    vi.useFakeTimers();
    const { awake } = await import('./ears');
    class Ctx {
      state = 'suspended';
      close = vi.fn(async () => undefined);
      async resume() {
        this.state = 'running';
      }
    }
    vi.stubGlobal('AudioContext', Ctx);
    const good = new Ctx() as unknown as AudioContext;
    expect(await awake(good)).toBe(good);
    const stuck = Object.assign(new Ctx(), { resume: () => new Promise<void>(() => undefined) });
    const got = awake(stuck as unknown as AudioContext);
    await vi.advanceTimersByTimeAsync(1000);
    expect((await got).state).toBe('running');
    expect(await got).not.toBe(stuck);
    expect(stuck.close).toHaveBeenCalled();
    vi.useRealTimers();
  });
});

describe('hearing without the PC', () => {
  it('writes a WAV that starts with the right header', async () => {
    const { wav } = await import('./ears');
    const out = wav(new Float32Array([0, 1, -1]), 16000);
    expect(new TextDecoder().decode(out.slice(0, 4))).toBe('RIFF');
    expect(new DataView(out.buffer).getUint32(24, true)).toBe(16000);
    expect([...new Int16Array(out.buffer, 44)]).toEqual([0, 32767, -32767]);
  });
  it('sends the recording to Google with the user’s key, and hears silence as nothing', async () => {
    vi.stubGlobal('OfflineAudioContext', class {
      decodeAudioData = async () => ({ getChannelData: () => new Float32Array(160) });
    });
    const { hearAlone } = await import('./ears');
    const link = { ...(await import('./phone')).loadLink(), google: GO };
    const said = ['What’s the weather?', '[silence]'];
    const fetchMock = vi.fn(async (_u: string, _i: RequestInit) => new Response(JSON.stringify({ choices: [{ message: { content: said.shift() } }] })));
    vi.stubGlobal('fetch', fetchMock);
    expect(await hearAlone(new Blob(['x']), 'en-US', link)).toBe('What’s the weather?');
    expect(await hearAlone(new Blob(['x']), 'en-US', link)).toBe('');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string).messages[0].content[1]).toMatchObject({ type: 'input_audio', input_audio: { format: 'wav' } });
    await expect(hearAlone(new Blob(['x']), 'en-US', { ...link, google: '' })).rejects.toThrow(/free Google key/);
  });
});
