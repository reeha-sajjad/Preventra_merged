import React, { useEffect, useState } from 'react';
import { Copy, Check } from 'lucide-react';

/** Click-to-copy patient id. Display only: copies text already on screen, calls no API, logs nothing.
 *  Stops propagation so a row's own click (open panel / navigate) does not fire. */
function fallbackCopy(text) {
  const prev = document.activeElement;
  const ta = document.createElement('textarea');
  ta.value = text; ta.setAttribute('readonly', '');
  Object.assign(ta.style, { position: 'fixed', top: '0', left: '0', opacity: '0' });
  document.body.appendChild(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  document.body.removeChild(ta);
  if (prev && typeof prev.focus === 'function') prev.focus();
  return ok ? Promise.resolve() : Promise.reject(new Error('copy failed'));
}
function copyText(text) {
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).catch(() => fallbackCopy(text));
  }
  return fallbackCopy(text);
}

export default function CopyableId({ id, className = '' }) {
  const [status, setStatus] = useState(null); // null | { kind: 'copied'|'failed', at: number }
  useEffect(() => {
    if (!status) return undefined;
    const t = window.setTimeout(() => setStatus(null), 1500);
    return () => window.clearTimeout(t);
  }, [status]);
  const onClick = (e) => {
    e.stopPropagation(); e.preventDefault();
    copyText(String(id)).then(
      () => setStatus({ kind: 'copied', at: Date.now() }),
      () => setStatus({ kind: 'failed', at: Date.now() }));
  };
  // Enter/Space on the button must not reach any row key handler.
  const onKeyDown = (e) => { if (e.key === 'Enter' || e.key === ' ') e.stopPropagation(); };
  const copied = status?.kind === 'copied';
  return (
    <span className="relative inline-flex items-center">
      <button type="button" onClick={onClick} onKeyDown={onKeyDown}
        title="Copy patient id" aria-label={`Copy patient id ${id}`}
        className={`group/copy inline-flex cursor-pointer items-center gap-1 rounded-sm text-left hover:underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ns-navy ${className}`}>
        <span>{id}</span>
        {copied
          ? <Check size={13} className="shrink-0 text-risk-low" aria-hidden="true" />
          : <Copy size={13} className="shrink-0 text-gray-500 opacity-0 transition-opacity group-hover/copy:opacity-100 group-focus-visible/copy:opacity-100" aria-hidden="true" />}
      </button>
      <span role="status" aria-live="polite"
        className={status ? 'pointer-events-none absolute left-full top-1/2 z-10 ml-1 -translate-y-1/2 whitespace-nowrap rounded-md border border-gray-200 bg-white px-1.5 py-0.5 text-xs font-medium shadow-sm ' + (copied ? 'text-risk-low' : 'text-gray-700') : 'sr-only'}>
        {status ? (copied ? 'Copied' : "Couldn't copy") : ''}
      </span>
    </span>
  );
}
