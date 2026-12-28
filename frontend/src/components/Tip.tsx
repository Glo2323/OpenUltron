import {
  cloneElement,
  isValidElement,
  useId,
  useRef,
  type ReactElement,
  type ReactNode,
} from 'react';

export type TipSide = 'top' | 'bottom' | 'left' | 'right';

/**
 * A small accessible tooltip: the text is always in the DOM as a bubble with
 * role="tooltip", its control points at it with aria-describedby, and CSS shows it
 * on hover or keyboard focus.
 *
 * Keyboard focus, not any focus: `:focus-within` also matches a mouse click, which
 * left the bubble hanging over the menu its button had just opened. The CSS uses
 * `:has(:focus-visible)` instead (see `.jv-tip` in UltronPage).
 *
 * The wrapper is `inline-flex` so it can sit beside an icon, and the drawer restyles
 * it as a column so it can wrap a label's text *and* its field: focusing the field
 * then opens the tip.
 */
export function Tip({
  text,
  children,
  side = 'top',
}: {
  text: string;
  children: ReactNode;
  side?: TipSide;
}): ReactElement {
  const id = `${useId()}-tip`;
  const bubble = useRef<HTMLSpanElement>(null);
  // The bubble is centered on its control, so a control near an edge pushes it
  // out: the Settings tip ran off the right at 1440 wide, and the Tools,
  // Hands-free and mic tips started left of the screen at 390. The CSS stays the
  // default; this only shifts the bubble by the overflow it measures when shown.
  // Side placements (left/right) are skipped: their left/right is not centered.
  const place = (): void => {
    const el = bubble.current;
    if (!el || side === 'left' || side === 'right') return;
    el.style.left = '';
    const rect = el.getBoundingClientRect();
    const margin = 8;
    const overRight = rect.right - (window.innerWidth - margin);
    const overLeft = margin - rect.left;
    if (overRight > 0) el.style.left = `calc(50% - ${Math.ceil(overRight)}px)`;
    else if (overLeft > 0) el.style.left = `calc(50% + ${Math.ceil(overLeft)}px)`;
  };
  // The described element is the control itself, so a screen reader reads the tip
  // when the control is reached — and nothing is announced for the bubble alone.
  const control = isValidElement<{ 'aria-describedby'?: string }>(children) ? (
    cloneElement(children, {
      'aria-describedby': [children.props['aria-describedby'], id]
        .filter(Boolean)
        .join(' '),
    })
  ) : (
    <span aria-describedby={id}>{children}</span>
  );
  return (
    <span
      className={`jv-tip jv-tip-${side}`}
      onMouseEnter={place}
      onFocusCapture={place}
    >
      {control}
      {/* aria-hidden keeps the bubble out of its container's *name*: in the drawer
          the bubble sits inside the <label>, so its text would otherwise be read as
          part of the field's name. It stays announced through aria-describedby,
          which reaches a referenced hidden node. */}
      <span
        className="jv-tip-bubble"
        role="tooltip"
        id={id}
        aria-hidden="true"
        ref={bubble}
      >
        {text}
      </span>
    </span>
  );
}

export default Tip;
