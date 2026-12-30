import { describe, expect, it } from 'vitest';
import { holdFocus, trackFocus } from './useDialogFocus';

// The tests run without a browser DOM, so this is the smallest stand-in that has what
// holdFocus uses: focus, contains, querySelectorAll and keydown/focusout listeners.
type Listener = (e: { key?: string; shiftKey?: boolean; target?: unknown; preventDefault: () => void }) => void;
class FakeDoc {
  activeElement: FakeEl | null = null;
  body!: FakeEl;
  listeners: Record<string, Listener[]> = {};
  addEventListener(type: string, fn: Listener) {
    (this.listeners[type] ??= []).push(fn);
  }
  removeEventListener(type: string, fn: Listener) {
    this.listeners[type] = (this.listeners[type] ?? []).filter((f) => f !== fn);
  }
  contains(el: FakeEl) {
    return this.body.contains(el);
  }
  /** Presses Tab the way a browser does: listeners first, then focus moves on if none prevented it. */
  tab(shiftKey = false) {
    let prevented = false;
    for (const fn of this.listeners.keydown ?? []) fn({ key: 'Tab', shiftKey, preventDefault: () => (prevented = true) });
    if (prevented) return;
    const all = this.body.focusables();
    const i = all.indexOf(this.activeElement!);
    all[(i + (shiftKey ? -1 : 1) + all.length) % all.length]?.focus();
  }
}
class FakeEl {
  children: FakeEl[] = [];
  offsetParent = {};
  constructor(public doc: FakeDoc, public name: string, public focusable = true) {}
  add(...kids: FakeEl[]) {
    this.children.push(...kids);
    return this;
  }
  contains(el: FakeEl | null): boolean {
    return el === this || this.children.some((c) => c.contains(el));
  }
  focusables(): FakeEl[] {
    return this.children.flatMap((c) => [...(c.focusable ? [c] : []), ...c.focusables()]);
  }
  querySelectorAll() {
    return this.focusables();
  }
  focus() {
    const was = this.doc.activeElement;
    if (was && was !== this) for (const fn of this.doc.listeners.focusout ?? []) fn({ target: was, preventDefault: () => {} });
    this.doc.activeElement = this;
  }
}

function page() {
  const doc = new FakeDoc();
  const el = (name: string, focusable = true) => new FakeEl(doc, name, focusable);
  const input = el('command box');
  const close = el('close');
  const link = el('link');
  const last = el('last button');
  const dialog = el('dialog', false).add(close, el('text', false).add(link), last);
  doc.body = el('body', false).add(input, el('mic'), dialog);
  trackFocus(doc as unknown as Document);
  return { doc, input, dialog, close, link, last };
}
const hold = (box: FakeEl, doc: FakeDoc) => holdFocus(box as unknown as HTMLElement, doc as unknown as Document);

describe('holdFocus', () => {
  it('moves focus into the dialog and keeps Tab and Shift+Tab inside it', () => {
    const { doc, input, dialog, close, link, last } = page();
    input.focus();
    const release = hold(dialog, doc);
    expect(doc.activeElement).toBe(close);
    const seen: (FakeEl | null)[] = [];
    for (let i = 0; i < 6; i++) {
      doc.tab();
      seen.push(doc.activeElement);
      expect(dialog.contains(doc.activeElement)).toBe(true);
    }
    expect(seen.slice(0, 3)).toEqual([link, last, close]);
    doc.tab(true);
    expect(doc.activeElement).toBe(last);
    release();
  });

  it('gives focus back to what had it before', () => {
    const { doc, input, dialog } = page();
    input.focus();
    const release = hold(dialog, doc);
    release();
    expect(doc.activeElement).toBe(input);
  });

  it('still finds the command box when a button inside took focus first (autoFocus)', () => {
    const { doc, input, dialog, close } = page();
    input.focus(); // typing
    close.focus(); // the pop-up opened by itself and its Close button is autoFocus
    const release = hold(dialog, doc);
    expect(doc.activeElement).toBe(close);
    release();
    expect(doc.activeElement).toBe(input);
  });

  it('stops trapping Tab once released', () => {
    const { doc, input, dialog } = page();
    input.focus();
    hold(dialog, doc)();
    doc.tab();
    expect(doc.activeElement?.name).toBe('mic');
  });
});
