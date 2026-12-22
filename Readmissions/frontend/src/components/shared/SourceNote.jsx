import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { Info } from 'lucide-react';

/**
 * "Where these numbers come from": an icon that opens a short note on hover, on
 * keyboard focus, and on click or tap (pinned until clicked again, Escape or a
 * click outside). Spans throughout, so it is valid inside a heading or a paragraph.
 * With fixed, the note is placed against the viewport instead, so a scrolling box around it (a table in an overflow-x-auto wrapper) cannot clip it.
 */
export default function SourceNote({ label = 'Where these numbers come from', fixed = false, children }) {
  const [pinned, setPinned] = useState(false);
  const [peek, setPeek] = useState(false);
  const [shift, setShift] = useState(0);
  const ref = useRef(null);
  const button = useRef(null);
  const note = useRef(null);
  const [pos, setPos] = useState({ top: 0, left: 0 });   // fixed mode only: viewport px
  const id = useId();
  const open = pinned || peek;

  // Where the note sits across the icon: its left edge is the icon's, moved left just far enough that the
  // whole note stays on screen (a phone, with the icon right of centre). Measured as it opens.
  const place = () => {
    const rect = button.current?.getBoundingClientRect();
    if (!rect) return;
    const view = document.documentElement.clientWidth;
    const width = Math.min(288, view - 32);          // w-72, and the max-w below
    const s = Math.round(Math.max(8 - rect.left, Math.min(0, view - 8 - width - rect.left)));
    setShift(s);
    if (fixed) {
      // Below the icon; above it instead when there is no room below and there is room above.
      const h = note.current?.offsetHeight || 0;
      const below = rect.bottom + 4;
      const up = h && below + h > window.innerHeight - 8 && rect.top - 4 - h >= 8;
      setPos({ top: Math.round(up ? rect.top - 4 - h : below), left: Math.round(rect.left + s) });
    }
  };

  useEffect(() => {
    if (!open) return undefined;
    const close = () => { setPinned(false); setPeek(false); };
    const onDown = (e) => { if (ref.current && !ref.current.contains(e.target)) close(); };
    const onKey = (e) => { if (e.key === 'Escape') close(); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('touchstart', onDown);
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', place);
    if (fixed) window.addEventListener('scroll', place, true);   // capture: <main> and the table box scroll, not the window
    return () => {
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('touchstart', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  // Fixed mode: measure the note once it is on screen, so it can flip above the icon before it paints.
  // eslint-disable-next-line react-hooks/set-state-in-effect, react-hooks/exhaustive-deps
  useLayoutEffect(() => { if (open && fixed) place(); }, [open]);

  // Hover only opens the note for a mouse: a touch tap would otherwise leave it stuck open.
  return (
    <span ref={ref} className="relative inline-flex align-middle"
      onPointerEnter={(e) => { if (e.pointerType === 'mouse') { place(); setPeek(true); } }}
      onPointerLeave={(e) => e.pointerType === 'mouse' && setPeek(false)}>
      <button ref={button} type="button" aria-label={label} aria-expanded={open} aria-controls={open ? id : undefined}
        onClick={() => { if (pinned) { setPinned(false); setPeek(false); } else { place(); setPinned(true); } }}
        onFocus={() => { place(); setPeek(true); }}
        onBlur={(e) => { if (!ref.current?.contains(e.relatedTarget)) setPeek(false); }}
        className="rounded-full p-0.5 text-gray-500 hover:text-ns-navy focus:outline-none focus-visible:ring-2 focus-visible:ring-ns-navy/40">
        <Info size={15} aria-hidden="true" />
      </button>
      {open && (
        <span ref={note} id={id} style={fixed ? { top: pos.top, left: pos.left } : { left: shift }}
          className={`${fixed ? 'fixed' : 'absolute top-full mt-1'} z-30 block w-72 max-w-[calc(100vw-2rem)] rounded-lg border border-gray-200 bg-white p-3 text-xs font-normal leading-relaxed normal-case tracking-normal text-left text-gray-700 shadow-lg`}>
          {children}
        </span>
      )}
    </span>
  );
}
