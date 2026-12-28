import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { UpdateBanner } from './UpdateBanner';

const kept = new Map<string, string>();
const update = { version: '1.2.0', url: 'https://github.com/x/y/releases/tag/ultron-v1.2.0' };

beforeEach(() => {
  kept.clear();
  vi.stubGlobal('localStorage', { getItem: (k: string) => kept.get(k) ?? null });
});

afterEach(() => vi.unstubAllGlobals());

describe('UpdateBanner', () => {
  it('names the release and links to its notes', () => {
    const html = renderToStaticMarkup(<UpdateBanner update={update} />);
    expect(html).toContain('Ultron v1.2.0 is out');
    expect(html).toContain(`href="${update.url}"`);
  });

  it('stays away without an update', () => {
    expect(renderToStaticMarkup(<UpdateBanner update={null} />)).toBe('');
  });

  it('hides a dismissed version, but not the next one', () => {
    kept.set('ultron.update.hidden', '1.2.0');
    expect(renderToStaticMarkup(<UpdateBanner update={update} />)).toBe('');
    expect(renderToStaticMarkup(<UpdateBanner update={{ ...update, version: '1.3.0' }} />)).toContain('v1.3.0');
  });
});
