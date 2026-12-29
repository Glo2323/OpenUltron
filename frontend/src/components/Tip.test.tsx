import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { Tip } from './Tip';

/** Pull the id out of the bubble so the test can check what points at it. */
const bubbleId = (html: string): string => {
  const m = /class="jv-tip-bubble"[^>]*id="([^"]+)"/.exec(html);
  if (!m) throw new Error(`no bubble id in ${html}`);
  return m[1];
};

describe('Tip', () => {
  it('renders the trigger and an accessible tooltip bubble', () => {
    const html = renderToStaticMarkup(
      <Tip text="Vision mode: show Ultron anything through your webcam">
        <button type="button">Vision mode</button>
      </Tip>,
    );
    expect(html).toContain('Vision mode');
    expect(html).toContain('role="tooltip"');
    expect(html).toContain('Vision mode: show Ultron anything through your webcam');
    expect(html).toContain('jv-tip jv-tip-top');
  });

  it('points the control at the bubble with aria-describedby', () => {
    // Screen readers need the link: the bubble is not inside the control.
    const html = renderToStaticMarkup(
      <Tip text="Settings: look and voice">
        <button aria-label="Settings">S</button>
      </Tip>,
    );
    const id = bubbleId(html);
    expect(html).toContain(`aria-describedby="${id}"`);
    expect(html.indexOf('aria-describedby')).toBeLessThan(html.indexOf('jv-tip-bubble'));
  });

  it('keeps a describedby the control already had', () => {
    const html = renderToStaticMarkup(
      <Tip text="Extra detail">
        <button aria-describedby="shortcut-keys">Save</button>
      </Tip>,
    );
    const id = bubbleId(html);
    expect(html).toContain(`aria-describedby="shortcut-keys ${id}"`);
  });

  it('describes a plain text child instead of leaving it unlinked', () => {
    const html = renderToStaticMarkup(
      <Tip text="Hands-free">
        <span>Hands-free</span>
      </Tip>,
    );
    const id = bubbleId(html);
    expect(html).toContain(`<span aria-describedby="${id}">Hands-free</span>`);
  });

  it('hides the bubble from its container name but keeps it described', () => {
    // In the drawer the bubble is inside the <label>, so Chrome folds its text into
    // the field's accessible name unless the bubble is aria-hidden. A hidden node
    // that aria-describedby points at is still announced as the description.
    const html = renderToStaticMarkup(
      <label>
        <span>Look</span>
        <Tip text="How Ultron looks on screen">
          <select defaultValue="orb">
            <option value="orb">Orb</option>
          </select>
        </Tip>
      </label>,
    );
    const id = bubbleId(html);
    expect(html).toContain(`aria-describedby="${id}"`);
    expect(html).toContain('aria-hidden="true"');
  });

  it('gives every tip its own bubble id', () => {
    const html = renderToStaticMarkup(
      <>
        <Tip text="one">
          <button>1</button>
        </Tip>
        <Tip text="two">
          <button>2</button>
        </Tip>
      </>,
    );
    const ids = [...html.matchAll(/class="jv-tip-bubble"[^>]*id="([^"]+)"/g)].map(
      (m) => m[1],
    );
    expect(ids).toHaveLength(2);
    expect(new Set(ids).size).toBe(2);
  });

  it('supports placing the bubble on every side', () => {
    for (const side of ['top', 'bottom', 'left', 'right'] as const) {
      const html = renderToStaticMarkup(
        <Tip text="hello" side={side}>
          <span>x</span>
        </Tip>,
      );
      expect(html).toContain(`jv-tip jv-tip-${side}`);
    }
  });

  it('keeps children interactive (wraps, does not replace them)', () => {
    const html = renderToStaticMarkup(
      <Tip text="Settings">
        <button aria-label="Settings" className="jv-icon">
          S
        </button>
      </Tip>,
    );
    expect(html).toContain('aria-label="Settings"');
    expect(html).toContain('class="jv-icon"');
    expect(html).toContain('role="tooltip"');
    expect(html).toContain('>Settings</span>');
  });
});
