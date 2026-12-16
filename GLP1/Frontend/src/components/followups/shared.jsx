import { useEffect, useState } from 'react';
import { X, Loader2, PhoneMissed, Phone } from 'lucide-react';
import { api } from '../../data/api';
import { useRole } from '../../context/RoleContext';
import { OUTCOMES, TRY_RESULTS, nextTry, when } from './format';

// Shared by the patient page's follow-up card and the Follow-ups page.

export function UrgencyPill({ urgency }) {
  const urgent = urgency === 'urgent';
  return (
    <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold whitespace-nowrap"
          style={{ background: urgent ? '#FFEBEE' : '#EBF4FF', color: urgent ? '#C62828' : '#1B4F8A' }}>
      {urgent ? 'Urgent' : 'Routine'}
    </span>
  );
}

export function StatusPill({ f }) {
  const s = f.status === 'done'
    ? { bg: '#E8F5E9', fg: '#2E7D32', text: `Done · ${f.outcome_label}` }
    : f.status === 'in_progress'
      ? { bg: '#FFF3E0', fg: '#EF6C00', text: `In progress · ${f.taken_by?.name}` }
      : { bg: '#F1F5F9', fg: '#475569', text: 'Waiting for a case manager' };
  return (
    <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold"
          style={{ background: s.bg, color: s.fg }}>
      {s.text}
    </span>
  );
}

/** Mark a follow-up done: outcome plus an optional note. */
export function DoneDialog({ followup, onClose, onDone }) {
  const { isManager } = useRole();
  // "Unable to reach patient" needs tries on enough different days; an admin may close it sooner, saying why.
  const needed = followup.tries_needed ?? 3;
  const tried = followup.try_days ?? 0;
  const early = tried < needed;
  const [outcome, setOutcome] = useState(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const save = async (e) => {
    e.preventDefault();
    if (!outcome) { setError('Choose what happened.'); return; }
    if (outcome === 'unreachable' && early && note.trim().length < 5) {
      setError('Say why it is being closed before the patient was tried on ' + needed + ' different days.'); return;
    }
    setBusy(true); setError(null);
    try {
      onDone(await api.finishFollowUp(followup.id, { outcome, note: note.trim() || undefined }));
    } catch (err) {
      setError(err.message); setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4" style={{ background: 'rgba(15,23,42,0.4)' }}
         onClick={onClose}>
      <form onSubmit={save} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true"
            aria-label="Record the outcome" className="card w-full max-w-md shadow-2xl" style={{ padding: 0 }}>
        <div className="flex items-start justify-between px-5 py-4 border-b border-gray-100">
          <div>
            <h2 className="text-base font-semibold text-gray-800">Record the outcome</h2>
            <p className="text-xs text-gray-500 mt-0.5">
              Patient #{followup.patient_idx} · asked by {followup.requested_by?.pharmacy || followup.requested_by?.name}
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="text-gray-500 hover:text-gray-600"><X size={18} /></button>
        </div>
        <div className="px-5 py-4 space-y-4">
          <fieldset className="space-y-2">
            <legend className="text-xs font-semibold uppercase tracking-wider text-gray-500 mb-2">How did it end?</legend>
            {OUTCOMES.map((o) => {
              const locked = o.key === 'unreachable' && early && !isManager;
              const hint = o.key === 'unreachable' && early
                ? (isManager ? `Tried on ${tried} of ${needed} days - as admin you can close it now, with a note`
                             : `Try on ${needed} different days first - ${tried} of ${needed} so far. Record each attempt with "Couldn't reach".`)
                : o.hint;
              return (
                <label key={o.key}
                  className={`flex items-center gap-3 rounded-lg border px-3 py-2.5 transition-colors ${locked ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}
                  style={outcome === o.key ? { borderColor: o.color, background: `${o.color}0D` } : { borderColor: '#E2E8F0' }}>
                  <input type="radio" name="outcome" className="sr-only" disabled={locked}
                         checked={outcome === o.key} onChange={() => setOutcome(o.key)} />
                  <o.icon size={16} style={{ color: o.color }} />
                  <span className="flex-1">
                    <span className="block text-sm font-medium text-gray-800">{o.label}</span>
                    <span className="block text-xs text-gray-500">{hint}</span>
                  </span>
                </label>
              );
            })}
          </fieldset>
          <label className="block">
            <span className="text-xs font-semibold uppercase tracking-wider text-gray-500">
              Note for the care team {outcome === 'unreachable' && early ? '(required: why close it now)' : '(optional)'}
            </span>
            <textarea value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} rows={2}
              placeholder={outcome === 'booked' ? 'e.g. Tuesday clinic, 10:30' : outcome === 'referred' ? 'e.g. Passed to Dr Patel about nausea' : 'What was agreed or done'}
              className="mt-1.5 w-full text-sm rounded-lg border border-gray-200 px-3 py-2 focus:outline-none focus:ring-1 focus:ring-blue-400" />
          </label>
          {outcome === 'booked' && <p className="text-[11px] text-gray-500">Book the appointment in the hospital&rsquo;s own system first. This only records that it was dealt with.</p>}
          {error && <p className="rounded-md px-3 py-2 text-sm" style={{ background: '#FFEBEE', color: '#C62828' }}>{error}</p>}
        </div>
        <div className="flex justify-end gap-2 px-5 py-3 border-t border-gray-100">
          <button type="button" onClick={onClose}
            className="text-sm px-4 py-2 rounded-lg border border-gray-200 text-gray-600 hover:bg-gray-50">Cancel</button>
          <button type="submit" disabled={busy}
            className="inline-flex items-center gap-2 text-sm font-semibold px-4 py-2 rounded-lg text-white disabled:opacity-50"
            style={{ background: 'var(--color-primary)' }}>
            {busy && <Loader2 size={15} className="animate-spin" />} Save outcome
          </button>
        </div>
      </form>
    </div>
  );
}

/** Hand a request to another case manager of the hospital (or, for an admin,
 *  assign an open one). Backend/core/followups.py hand_over. */
export function HandOverDialog({ followup, onClose, onDone }) {
  const [people, setPeople] = useState(null);
  const [to, setTo] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let live = true;
    api.getFollowUpHandlers()
      .then((d) => { if (live) setPeople(d.handlers.filter((h) => h.id !== followup.taken_by?.id)); })
      .catch((e) => { if (live) setError(e.message); });
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => { live = false; window.removeEventListener('keydown', onKey); };
  }, [followup, onClose]);

  const save = async (e) => {
    e.preventDefault();
    if (!to) { setError('Choose who to give it to.'); return; }
    setBusy(true); setError(null);
    try { onDone(await api.handOverFollowUp(followup.id, to)); }
    catch (err) { setError(err.message); setBusy(false); }
  };

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4" style={{ background: 'rgba(15,23,42,0.4)' }}
         onClick={onClose}>
      <form onSubmit={save} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true"
            aria-label="Hand over follow-up" className="card w-full max-w-sm shadow-2xl" style={{ padding: 0 }}>
        <div className="flex items-start justify-between px-5 py-4 border-b border-gray-100">
          <div>
            <h2 className="text-base font-semibold text-gray-800">
              {followup.status === 'open' ? 'Assign follow-up' : 'Hand over follow-up'}
            </h2>
            <p className="text-xs text-gray-500 mt-0.5">Patient #{followup.patient_idx}
              {followup.taken_by ? ` · now with ${followup.taken_by.name}` : ''}</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="text-gray-500 hover:text-gray-600"><X size={18} /></button>
        </div>
        <div className="px-5 py-4 space-y-3">
          {!people && !error && <div className="h-10 rounded-lg bg-gray-100 animate-pulse" />}
          {people && people.length === 0 && (
            <p className="text-sm text-gray-500">There is no other case manager in this hospital to give it to.</p>
          )}
          {people && people.length > 0 && (
            <label className="block">
              <span className="text-xs font-semibold uppercase tracking-wider text-gray-500">Give it to</span>
              <select value={to} onChange={(e) => setTo(e.target.value)}
                className="mt-1.5 w-full text-sm rounded-lg border border-gray-200 px-3 py-2 bg-white focus:outline-none focus:ring-1 focus:ring-blue-400">
                <option value="">Choose a case manager…</option>
                {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </label>
          )}
          <p className="text-[11px] text-gray-500">They become the person handling it. The change is kept in the request&rsquo;s history.</p>
          {error && <p className="rounded-md px-3 py-2 text-sm" style={{ background: '#FFEBEE', color: '#C62828' }}>{error}</p>}
        </div>
        <div className="flex justify-end gap-2 px-5 py-3 border-t border-gray-100">
          <button type="button" onClick={onClose}
            className="text-sm px-4 py-2 rounded-lg border border-gray-200 text-gray-600 hover:bg-gray-50">Cancel</button>
          <button type="submit" disabled={busy || !people?.length}
            className="inline-flex items-center gap-2 text-sm font-semibold px-4 py-2 rounded-lg text-white disabled:opacity-50"
            style={{ background: 'var(--color-primary)' }}>
            {busy && <Loader2 size={15} className="animate-spin" />} {followup.status === 'open' ? 'Assign' : 'Hand over'}
          </button>
        </div>
      </form>
    </div>
  );
}

/** Tries to reach the patient: one dot per day needed, and when the next try is due. */
export function TriesProgress({ f }) {
  const needed = f.tries_needed ?? 3;
  const days = f.try_days ?? 0;
  if (!f.tries?.length) return null;
  return (
    <div className="mt-1 flex items-center gap-1.5 text-[11px]">
      <span className="flex gap-0.5" aria-hidden="true">
        {Array.from({ length: needed }, (_, i) => (
          <span key={i} className="w-2 h-2 rounded-full" style={{ background: i < days ? '#EF6C00' : '#E2E8F0' }} />
        ))}
      </span>
      <span className="text-gray-600">Tried {days} of {needed} days</span>
      {f.status !== 'done' && f.next_try_at && (
        <span className="font-semibold" style={{ color: f.call_due ? '#C62828' : '#718096' }}>· next try {nextTry(f.next_try_at)}</span>
      )}
    </div>
  );
}

const ACTION_TEXT = {
  requested:       (a) => `Requested${a.urgency_label ? ` (${a.urgency_label.toLowerCase()})` : ''}`,
  taken:           () => 'Took it',
  try:             (a) => `Attempt ${a.try_number ?? ''}: ${a.result_label}`.replace('Attempt : ', 'Attempt: '),
  note:            () => 'Added a note',
  released:        () => 'Put it back in the queue',
  handed_over:     (a) => `Handed it to ${a.to?.name ?? 'a colleague'}`,
  moved:           (a) => `Moved it to ${a.to?.name ?? 'a colleague'} (${a.mode === 'permanent' ? 'patients moved for good' : 'cover'})`,
  done:            (a) => `Closed: ${a.outcome_label}`,
  pharmacy_report: (a) => `Pharmacy reported: ${a.problem_label ?? 'a problem'}`,
  patient_request: () => 'Patient asked to be contacted',
};

/** Who did what, and when, on one request - oldest first. */
export function Activity({ items }) {
  if (!items?.length) return <p className="text-xs text-gray-500">No activity recorded.</p>;
  return (
    <ol className="space-y-1.5">
      {items.map((a, i) => (
        <li key={i} className="flex gap-3 text-xs">
          <span className="w-28 flex-shrink-0 text-gray-500 tabular-nums">{when(a.at)}</span>
          <span className="text-gray-700">
            <span className="font-semibold">{a.by?.name || 'Someone'}</span>
            {a.by?.role && <span className="text-gray-400"> ({a.by.role.replace('_', ' ')})</span>}
            {' '}{(ACTION_TEXT[a.action] || (() => a.action))(a)}
          </span>
        </li>
      ))}
    </ol>
  );
}

function Modal({ label, onClose, onSubmit, children, width = 'max-w-md' }) {
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4" style={{ background: 'rgba(15,23,42,0.4)' }}
         onClick={onClose}>
      <form onSubmit={onSubmit} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true"
            aria-label={label} className={`card w-full ${width} shadow-2xl`} style={{ padding: 0 }}>
        {children}
      </form>
    </div>
  );
}

/** Log a call that did not reach the patient. Backend/core/followups.py log_try. */
export function TryDialog({ followup, onClose, onDone }) {
  const [result, setResult] = useState(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const needed = followup.tries_needed ?? 3;
  const days = followup.try_days ?? 0;

  const save = async (e) => {
    e.preventDefault();
    if (!result) { setError('Choose what happened on the call.'); return; }
    setBusy(true); setError(null);
    try { onDone(await api.logFollowUpTry(followup.id, { result, note: note.trim() || undefined })); }
    catch (err) { setError(err.message); setBusy(false); }
  };

  return (
    <Modal label="Couldn’t reach the patient" onClose={onClose} onSubmit={save}>
      <div className="flex items-start justify-between px-5 py-4 border-b border-gray-100">
        <div>
          <h2 className="text-base font-semibold text-gray-800 flex items-center gap-2"><PhoneMissed size={16} className="text-gray-400" /> Couldn&rsquo;t reach them this time</h2>
          <p className="text-xs text-gray-500 mt-0.5">Patient #{followup.patient_idx} · tried on {days} of {needed} days so far</p>
        </div>
        <button type="button" onClick={onClose} aria-label="Close" className="text-gray-500 hover:text-gray-600"><X size={18} /></button>
      </div>
      <div className="px-5 py-4 space-y-3">
        <fieldset className="space-y-1.5">
          <legend className="text-xs font-semibold uppercase tracking-wider text-gray-500 mb-2">What happened</legend>
          {TRY_RESULTS.map((t) => (
            <label key={t.key} className="flex items-center gap-3 rounded-lg border px-3 py-2 cursor-pointer text-sm"
                   style={result === t.key ? { borderColor: '#EF6C00', background: '#EF6C000D' } : { borderColor: '#E2E8F0' }}>
              <input type="radio" name="try" className="sr-only" checked={result === t.key} onChange={() => setResult(t.key)} />
              <Phone size={14} className="text-gray-400" /> {t.label}
            </label>
          ))}
        </fieldset>
        <label className="block">
          <span className="text-xs font-semibold uppercase tracking-wider text-gray-500">Note (optional)</span>
          <textarea value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} rows={2}
            placeholder="e.g. Rang the mobile, voicemail full"
            className="mt-1.5 w-full text-sm rounded-lg border border-gray-200 px-3 py-2 focus:outline-none focus:ring-1 focus:ring-blue-400" />
        </label>
        <p className="text-[11px] text-gray-500">
          The next try will be due tomorrow, and will show in your bell and on Today. After tries on {needed} different days
          you can close it as &ldquo;Unable to reach patient&rdquo;. If you did reach them, choose &ldquo;Reached them&rdquo; instead.
        </p>
        {error && <p className="rounded-md px-3 py-2 text-sm" style={{ background: '#FFEBEE', color: '#C62828' }}>{error}</p>}
      </div>
      <div className="flex justify-end gap-2 px-5 py-3 border-t border-gray-100">
        <button type="button" onClick={onClose} className="text-sm px-4 py-2 rounded-lg border border-gray-200 text-gray-600 hover:bg-gray-50">Cancel</button>
        <button type="submit" disabled={busy} className="inline-flex items-center gap-2 text-sm font-semibold px-4 py-2 rounded-lg text-white disabled:opacity-50"
                style={{ background: 'var(--color-primary)' }}>
          {busy && <Loader2 size={15} className="animate-spin" />} Log the try
        </button>
      </div>
    </Modal>
  );
}

/** Hospital admin: move one case manager's work to another. Backend/core/followups.py move_work. */
export function MoveWorkDialog({ onClose, onDone }) {
  const [people, setPeople] = useState(null);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [mode, setMode] = useState('cover');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);

  useEffect(() => {
    let live = true;
    api.getFollowUpHandlers().then((d) => live && setPeople(d.handlers)).catch((e) => live && setError(e.message));
    return () => { live = false; };
  }, []);

  const save = async (e) => {
    e.preventDefault();
    if (result) { onDone(result); return; }
    if (!from || !to) { setError('Choose who the work moves from and to.'); return; }
    if (from === to) { setError('Choose two different case managers.'); return; }
    setBusy(true); setError(null);
    try { setResult(await api.moveCaseManagerWork({ from_id: from, to_id: to, mode })); }
    catch (err) { setError(err.message); }
    setBusy(false);
  };

  const MODES = [
    { key: 'cover', label: 'Cover (for example holiday or sick leave)',
      hint: 'Their open follow-ups move to the colleague. Their patients stay theirs.' },
    { key: 'permanent', label: 'Permanent',
      hint: 'Their open follow-ups move, and their patients get the colleague as their case manager.' },
  ];
  const select = (value, set, label, exclude) => (
    <label className="block">
      <span className="text-xs font-semibold uppercase tracking-wider text-gray-500">{label}</span>
      <select value={value} onChange={(e) => set(e.target.value)}
        className="mt-1.5 w-full text-sm rounded-lg border border-gray-200 px-3 py-2 bg-white focus:outline-none focus:ring-1 focus:ring-blue-400">
        <option value="">Choose a case manager…</option>
        {(people || []).filter((p) => p.id !== exclude).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
    </label>
  );

  return (
    <Modal label="Move a case manager's work" onClose={onClose} onSubmit={save}>
      <div className="flex items-start justify-between px-5 py-4 border-b border-gray-100">
        <div>
          <h2 className="text-base font-semibold text-gray-800">Move a case manager&rsquo;s work</h2>
          <p className="text-xs text-gray-500 mt-0.5">For example when someone is on leave and their patients need follow-up.</p>
        </div>
        <button type="button" onClick={onClose} aria-label="Close" className="text-gray-500 hover:text-gray-600"><X size={18} /></button>
      </div>
      {result ? (
        <div className="px-5 py-5 text-sm text-gray-700 space-y-1">
          <p><span className="font-semibold">{result.moved_requests}</span> open follow-up{result.moved_requests === 1 ? '' : 's'} moved from {result.from} to {result.to}.</p>
          {result.mode === 'permanent' && <p><span className="font-semibold">{result.moved_patients}</span> patient{result.moved_patients === 1 ? '' : 's'} now have {result.to} as their case manager.</p>}
          <p className="text-xs text-gray-500">{result.to}&rsquo;s bell shows what was handed over. Each request&rsquo;s activity records the move.</p>
        </div>
      ) : (
        <div className="px-5 py-4 space-y-3">
          {!people && !error && <div className="h-10 rounded-lg bg-gray-100 animate-pulse" />}
          {people && (<>
            {select(from, setFrom, 'Move work from', null)}
            {select(to, setTo, 'To', from)}
            <fieldset className="space-y-1.5">
              <legend className="text-xs font-semibold uppercase tracking-wider text-gray-500 mb-2">How</legend>
              {MODES.map((m) => (
                <label key={m.key} className="flex items-start gap-3 rounded-lg border px-3 py-2 cursor-pointer"
                       style={mode === m.key ? { borderColor: 'var(--color-primary)', background: '#1B4F8A0D' } : { borderColor: '#E2E8F0' }}>
                  <input type="radio" name="mode" className="mt-1" checked={mode === m.key} onChange={() => setMode(m.key)} />
                  <span><span className="block text-sm font-medium text-gray-800">{m.label}</span>
                    <span className="block text-xs text-gray-500">{m.hint}</span></span>
                </label>
              ))}
            </fieldset>
          </>)}
          {error && <p className="rounded-md px-3 py-2 text-sm" style={{ background: '#FFEBEE', color: '#C62828' }}>{error}</p>}
        </div>
      )}
      <div className="flex justify-end gap-2 px-5 py-3 border-t border-gray-100">
        {!result && <button type="button" onClick={onClose} className="text-sm px-4 py-2 rounded-lg border border-gray-200 text-gray-600 hover:bg-gray-50">Cancel</button>}
        <button type="submit" disabled={busy || (!result && !people)} className="inline-flex items-center gap-2 text-sm font-semibold px-4 py-2 rounded-lg text-white disabled:opacity-50"
                style={{ background: 'var(--color-primary)' }}>
          {busy && <Loader2 size={15} className="animate-spin" />} {result ? 'Close' : 'Move work'}
        </button>
      </div>
    </Modal>
  );
}
