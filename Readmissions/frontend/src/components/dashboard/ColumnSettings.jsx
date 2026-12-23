import React, { useEffect, useId, useRef, useState } from 'react';
import { Settings2 } from 'lucide-react';

/** The worklist's "Columns" menu: which columns the table shows. The phone
 *  cards have no columns, so it is hidden there. */
export default function ColumnSettings({ columns, shown, onToggle }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const buttonRef = useRef(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    const onKey = (e) => {
      if (e.key !== 'Escape') return;
      setOpen(false);
      buttonRef.current?.focus();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <div className="relative hidden md:block" ref={ref}>
      <button
        ref={buttonRef}
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        className="flex items-center space-x-2 px-3 py-1.5 text-sm font-medium text-gray-600 border border-gray-300 rounded-lg hover:bg-gray-50 transition-colors"
      >
        <Settings2 size={16} />
        <span>Columns</span>
      </button>

      {open && (
        <div
          id={panelId}
          role="group"
          aria-label="Columns"
          className="absolute right-0 z-30 mt-1 w-56 rounded-xl border border-gray-200 bg-white p-2 shadow-lg"
        >
          {columns.map((c) => (
            <label key={c.key} className="flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm text-gray-700 hover:bg-gray-50">
              <input
                type="checkbox"
                className="accent-ns-navy"
                checked={shown.includes(c.key)}
                disabled={c.alwaysOn}
                onChange={() => onToggle(c.key)}
              />
              <span>{c.label}</span>
              {c.alwaysOn && <span className="ml-auto text-[11px] text-gray-500">Required</span>}
            </label>
          ))}
        </div>
      )}
    </div>
  );
}
