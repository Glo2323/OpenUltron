import { useEffect, useRef } from 'react';

const FOCUSABLE =
  'button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])';

// The element that last lost focus. A dialog whose button is marked autoFocus has taken
// focus before its effect runs, so this is how it still finds what was focused before it.
let lastBlurred: Element | null = null;
const tracked = new WeakSet<Document>();
export function trackFocus(doc: Document) {
  if (tracked.has(doc)) return;
  tracked.add(doc);
  doc.addEventListener('focusout', (e) => (lastBlurred = e.target as Element), true);
}
if (typeof document !== 'undefined') trackFocus(document);

/**
 * Keeps Tab inside `box` and returns a cleanup that gives focus back to what had it
 * before (the command box, say, when a pop-up opens by itself while you type).
 */
export function holdFocus(box: HTMLElement, doc: Document = document): () => void {
  const active = doc.activeElement as HTMLElement | null;
  const before = (active && box.contains(active) ? lastBlurred : active) as HTMLElement | null;
  const focusables = () =>
    [...box.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => el.offsetParent !== null || el === doc.activeElement);
  // a child marked autoFocus has already taken focus: keep it
  if (!box.contains(doc.activeElement)) (focusables()[0] ?? box).focus({ preventScroll: true });
  const onKey = (e: KeyboardEvent) => {
    if (e.key !== 'Tab') return;
    const els = focusables();
    if (!els.length) return;
    const first = els[0];
    const last = els[els.length - 1];
    const inside = box.contains(doc.activeElement);
    if (e.shiftKey && (doc.activeElement === first || !inside)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && (doc.activeElement === last || !inside)) {
      e.preventDefault();
      first.focus();
    }
  };
  doc.addEventListener('keydown', onKey);
  return () => {
    doc.removeEventListener('keydown', onKey);
    if (before && before !== doc.body && doc.contains(before)) before.focus({ preventScroll: true });
  };
}

/**
 * holdFocus for a React dialog while `open`. Attach the returned ref to the dialog
 * element; give that element tabIndex={-1} so it can take focus when it has nothing
 * focusable inside.
 */
export function useDialogFocus<T extends HTMLElement = HTMLElement>(open: boolean) {
  const ref = useRef<T | null>(null);
  useEffect(() => {
    if (!open || !ref.current) return;
    return holdFocus(ref.current);
  }, [open]);
  return ref;
}
