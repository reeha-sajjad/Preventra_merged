import React, { useEffect, useState } from 'react';
import { X, Loader2, PhoneMissed, Phone } from 'lucide-react';
import { finishFollowUp, logFollowUpTry, handOverFollowUp, getFollowUpHandlers, moveCaseManagerWork } from '../../api';
import { readClaims } from '../../api/auth';
import { can, MANAGER_ROLES } from '../../roles';
import { OUTCOMES, TRY_RESULTS, nextTry, when } from './format';

// Shared by the patient page's follow-up card and the Follow-ups page. The same
// dialogs and words as GLP-1's (GLP1/Frontend/src/components/followups/shared.jsx).

export function UrgencyPill({ urgency }) {
  const urgent = urgency === 'urgent';
  return (
    <span className={`inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${
      urgent ? 'bg-red-50 text-risk-high' : 'bg-ns-navy/10 text-ns-navy'}`}>
      {urgent ? 'Urgent' : 'Routine'}
    </span>
  );
}

export function StatusPill({ f }) {
  const s = f.status === 'done'
    ? ['bg-green-50 text-risk-low', `Done · ${f.outcome_label}`]
    : f.status === 'in_progress'
      ? ['bg-yellow-50 text-amber-700', `In progress · ${f.taken_by?.name}`]
      : ['bg-gray-100 text-gray-600', 'Waiting for a case manager'];
  return (
    <span className={`inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${s[0]}`}>{s[1]}</span>
  );
}

/** A dialog shell: closes on Escape or a click outside. */
function Modal({ label, onClose, onSubmit, children, width = 'max-w-md' }) {
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-900/40 p-4" onClick={onClose}>
      <form onSubmit={onSubmit} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true"
            aria-label={label} className={`w-full ${width} rounded-xl bg-white shadow-2xl`}>
        {children}
      </form>
    </div>
  );
}

function Header({ title, sub, onClose, icon }) {
  const Icon = icon;
  return (
    <div className="flex items-start justify-between border-b border-gray-100 px-5 py-4">
      <div>
        <h2 className="flex items-center gap-2 text-base font-semibold text-gray-800">
          {Icon && <Icon size={16} className="text-gray-400" />} {title}
        </h2>
        {sub && <p className="mt-0.5 text-xs text-gray-500">{sub}</p>}
      </div>
      <button type="button" onClick={onClose} aria-label="Close" className="text-gray-500 hover:text-gray-600"><X size={18} /></button>
    </div>
  );
}

function Footer({ onClose, busy, label, disabled }) {
  return (
    <div className="flex justify-end gap-2 border-t border-gray-100 px-5 py-3">
      {onClose && (
        <button type="button" onClick={onClose}
          className="rounded-md border border-gray-300 px-4 py-2 text-sm text-gray-600 hover:bg-gray-50">Cancel</button>
      )}
      <button type="submit" disabled={busy || disabled}
        className="inline-flex items-center gap-2 rounded-md bg-ns-navy px-4 py-2 text-sm font-semibold text-white hover:bg-ns-navy/90 disabled:opacity-50">
        {busy && <Loader2 size={15} className="animate-spin" />} {label}
      </button>
    </div>
  );
}

const ErrorLine = ({ error }) => error
  ? <p className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p> : null;

/** Record how a request ended: an outcome (required), an optional note, and for a booking when and where. */
export function DoneDialog({ followup, onClose, onDone }) {
  const isManager = can(MANAGER_ROLES);
  // "Unable to reach patient" needs attempts on enough different days; an admin may close it sooner, saying why.
  const needed = followup.tries_needed ?? 3;
  const tried = followup.try_days ?? 0;
  const early = tried < needed;
  const [outcome, setOutcome] = useState(null);
  const [note, setNote] = useState('');
  // Booked: when and where, which the patient and their caretaker are shown.
  const [appt, setAppt] = useState({ date: '', time: '', place: '', with: '' });
  const setA = (key) => (e) => setAppt((a) => ({ ...a, [key]: e.target.value }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const save = async (e) => {
    e.preventDefault();
    if (!outcome) { setError('Choose how it ended.'); return; }
    if (outcome === 'unreachable' && early && note.trim().length < 5) {
      setError(`Say why it is being closed before the patient was tried on ${needed} different days.`); return;
    }
    setBusy(true); setError(null);
    try {
      const booking = outcome === 'booked' && appt.date ? appt : undefined;
      onDone(await finishFollowUp(followup.id, { outcome, note: note.trim() || undefined, appointment: booking }));
    } catch (err) {
      setError(err.message); setBusy(false);
    }
  };

  const input = 'mt-1 w-full rounded-md border border-gray-300 bg-white px-2 py-1.5 text-sm focus:border-ns-navy focus:outline-none';
  return (
    <Modal label="Record the outcome" onClose={onClose} onSubmit={save}>
      <Header title="Record the outcome" onClose={onClose}
        sub={`Patient ${followup.patient_id} · asked by ${followup.requested_by?.pharmacy || followup.requested_by?.name}`} />
      <div className="max-h-[70vh] space-y-4 overflow-y-auto px-5 py-4">
        <fieldset className="space-y-2">
          <legend className="mb-2 text-xs font-semibold uppercase tracking-wide text-gray-500">How did it end?</legend>
          {OUTCOMES.map((o) => {
            const Icon = o.icon;
            const locked = o.key === 'unreachable' && early && !isManager;
            const hint = o.key === 'unreachable' && early
              ? (isManager ? `Tried on ${tried} of ${needed} days - as admin you can close it now, with a note`
                           : `Try on ${needed} different days first - ${tried} of ${needed} so far. Record each attempt with “Couldn’t reach”.`)
              : o.hint;
            return (
              <label key={o.key}
                className={`flex items-center gap-3 rounded-lg border px-3 py-2.5 transition-colors ${
                  locked ? 'cursor-not-allowed opacity-50' : 'cursor-pointer'} ${
                  outcome === o.key ? 'border-ns-navy bg-ns-navy/5' : 'border-gray-200 hover:bg-gray-50'}`}>
                <input type="radio" name="outcome" className="sr-only" disabled={locked} checked={outcome === o.key}
                       onChange={() => setOutcome(o.key)} />
                <Icon size={16} className={o.tone} />
                <span className="flex-1">
                  <span className="block text-sm font-medium text-gray-800">{o.label}</span>
                  <span className="block text-xs text-gray-500">{hint}</span>
                </span>
              </label>
            );
          })}
        </fieldset>
        {outcome === 'booked' && (
          <fieldset className="rounded-lg border border-gray-200 bg-gray-50/60 p-3">
            <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-gray-500">The appointment</legend>
            <div className="grid grid-cols-2 gap-2">
              <label className="text-xs text-gray-600">Date
                <input type="date" value={appt.date} onChange={setA('date')} min={new Date().toISOString().slice(0, 10)} className={input} />
              </label>
              <label className="text-xs text-gray-600">Time
                <input type="time" value={appt.time} onChange={setA('time')} className={input} />
              </label>
              <label className="col-span-2 text-xs text-gray-600">Where
                <input value={appt.place} onChange={setA('place')} maxLength={120} placeholder="e.g. Cardiology clinic, 2nd floor" className={input} />
              </label>
              <label className="col-span-2 text-xs text-gray-600">With
                <input value={appt.with} onChange={setA('with')} maxLength={120} placeholder="e.g. Dr Michael Turner" className={input} />
              </label>
            </div>
            <p className="mt-2 text-[11px] text-gray-500">Optional, but the patient and their caretaker see it as their next appointment.</p>
          </fieldset>
        )}
        <label className="block">
          <span className="text-xs font-semibold uppercase tracking-wide text-gray-500">
            Note for the care team {outcome === 'unreachable' && early ? '(required: why close it now)' : '(optional)'}
          </span>
          <textarea value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} rows={2}
            placeholder={outcome === 'referred' ? 'e.g. Passed to Dr Turner about breathlessness' : 'What was agreed or done'}
            className="mt-1.5 w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-ns-navy focus:outline-none focus:ring-1 focus:ring-ns-navy" />
        </label>
        {outcome === 'booked' && (
          <p className="text-[11px] text-gray-500">Book the appointment in the hospital&rsquo;s own system first. This records what was arranged.</p>
        )}
        <ErrorLine error={error} />
      </div>
      <Footer onClose={onClose} busy={busy} label="Save outcome" />
    </Modal>
  );
}

/** "Thu 12 Nov, 10:30 · Cardiology clinic · with Dr Turner" */
export function appointmentText(a) {
  if (!a?.date) return '';
  const day = new Date(`${a.date}T00:00:00`).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
  return [a.time ? `${day}, ${a.time}` : day, a.place, a.with && `with ${a.with}`].filter(Boolean).join(' · ');
}

/** Attempts to reach the patient: one dot per day needed, and when the next is due. */
export function TriesProgress({ f }) {
  const needed = f.tries_needed ?? 3;
  const days = f.try_days ?? 0;
  if (!f.tries?.length) return null;
  return (
    <div className="mt-1 flex items-center gap-1.5 text-[11px]">
      <span className="flex gap-0.5" aria-hidden="true">
        {Array.from({ length: needed }, (_, i) => (
          <span key={i} className={`h-2 w-2 rounded-full ${i < days ? 'bg-amber-500' : 'bg-gray-200'}`} />
        ))}
      </span>
      <span className="text-gray-600">Tried {days} of {needed} days</span>
      {f.status !== 'done' && f.next_try_at && (
        <span className={`font-semibold ${f.call_due ? 'text-risk-high' : 'text-gray-500'}`}>· next attempt {nextTry(f.next_try_at)}</span>
      )}
    </div>
  );
}

const ACTION_TEXT = {
  requested:       (a) => `Requested${a.urgency_label ? ` (${a.urgency_label.toLowerCase()})` : ''}`,
  taken:           () => 'Took it',
  try:             (a) => `Attempt ${a.try_number ?? ''}: ${a.result_label}`.replace('Attempt : ', 'Attempt: '),
  note:            () => 'Added a note',
  released:        () => 'Put it back',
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
          <span className="w-28 shrink-0 tabular-nums text-gray-500">{when(a.at)}</span>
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

/** Record an attempt that did not reach the patient. api/followups.py log_try. */
export function TryDialog({ followup, onClose, onDone }) {
  const [result, setResult] = useState(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const needed = followup.tries_needed ?? 3;
  const days = followup.try_days ?? 0;

  const save = async (e) => {
    e.preventDefault();
    if (!result) { setError('Choose what happened.'); return; }
    setBusy(true); setError(null);
    try { onDone(await logFollowUpTry(followup.id, { result, note: note.trim() || undefined })); }
    catch (err) { setError(err.message); setBusy(false); }
  };

  return (
    <Modal label="Couldn’t reach the patient" onClose={onClose} onSubmit={save}>
      <Header icon={PhoneMissed} title="Couldn’t reach them this time" onClose={onClose}
        sub={`Patient ${followup.patient_id} · tried on ${days} of ${needed} days so far`} />
      <div className="space-y-3 px-5 py-4">
        <fieldset className="space-y-1.5">
          <legend className="mb-2 text-xs font-semibold uppercase tracking-wide text-gray-500">What happened</legend>
          {TRY_RESULTS.map((t) => (
            <label key={t.key} className={`flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 text-sm ${
              result === t.key ? 'border-amber-500 bg-amber-50' : 'border-gray-200 hover:bg-gray-50'}`}>
              <input type="radio" name="try" className="sr-only" checked={result === t.key} onChange={() => setResult(t.key)} />
              <Phone size={14} className="text-gray-400" /> {t.label}
            </label>
          ))}
        </fieldset>
        <label className="block">
          <span className="text-xs font-semibold uppercase tracking-wide text-gray-500">Note (optional)</span>
          <textarea value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} rows={2}
            placeholder="e.g. Rang the mobile, voicemail full"
            className="mt-1.5 w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-ns-navy focus:outline-none focus:ring-1 focus:ring-ns-navy" />
        </label>
        <p className="text-[11px] text-gray-500">
          The next attempt will be due tomorrow and will show in your bell - try a different time of day. After attempts
          on {needed} different days you can close it as &ldquo;Unable to reach patient&rdquo;.
        </p>
        <ErrorLine error={error} />
      </div>
      <Footer onClose={onClose} busy={busy} label="Save attempt" />
    </Modal>
  );
}

/** Give a request to another case manager - for example the department the patient moved to. */
export function HandOverDialog({ followup, onClose, onDone }) {
  const [people, setPeople] = useState(null);
  const [to, setTo] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    let live = true;
    getFollowUpHandlers()
      .then((d) => { if (live) setPeople(d.handlers.filter((h) => h.id !== followup.taken_by?.id)); })
      .catch((e) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [followup]);

  const save = async (e) => {
    e.preventDefault();
    if (!to) { setError('Choose who to give it to.'); return; }
    setBusy(true); setError(null);
    try { onDone(await handOverFollowUp(followup.id, to)); }
    catch (err) { setError(err.message); setBusy(false); }
  };

  return (
    <Modal label="Hand over follow-up" onClose={onClose} onSubmit={save} width="max-w-sm">
      <Header title={followup.status === 'open' ? 'Assign follow-up' : 'Hand over follow-up'} onClose={onClose}
        sub={`Patient ${followup.patient_id}${followup.taken_by ? ` · now with ${followup.taken_by.name}` : ''}`} />
      <div className="space-y-3 px-5 py-4">
        {!people && !error && <div className="h-10 animate-pulse rounded-lg bg-gray-100" />}
        {people && people.length === 0 && <p className="text-sm text-gray-500">There is no other case manager in this hospital to give it to.</p>}
        {people && people.length > 0 && (
          <label className="block">
            <span className="text-xs font-semibold uppercase tracking-wide text-gray-500">Give it to</span>
            <select value={to} onChange={(e) => setTo(e.target.value)}
              className="mt-1.5 w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm focus:border-ns-navy focus:outline-none">
              <option value="">Choose a case manager…</option>
              {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
        )}
        <p className="text-[11px] text-gray-500">They become the person handling it, and their bell tells them. The change is kept in the request&rsquo;s activity.</p>
        <ErrorLine error={error} />
      </div>
      <Footer onClose={onClose} busy={busy} disabled={!people?.length}
        label={followup.status === 'open' ? 'Assign' : 'Hand over'} />
    </Modal>
  );
}

/** Hospital admin: move one case manager's work to another. api/followups.py move_work. */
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
    getFollowUpHandlers().then((d) => live && setPeople(d.handlers)).catch((e) => live && setError(e.message));
    return () => { live = false; };
  }, []);

  const save = async (e) => {
    e.preventDefault();
    if (result) { onDone(result); return; }
    if (!from || !to) { setError('Choose who the work moves from and to.'); return; }
    if (from === to) { setError('Choose two different case managers.'); return; }
    setBusy(true); setError(null);
    try { setResult(await moveCaseManagerWork({ from_id: from, to_id: to, mode })); }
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
      <span className="text-xs font-semibold uppercase tracking-wide text-gray-500">{label}</span>
      <select value={value} onChange={(e) => set(e.target.value)}
        className="mt-1.5 w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm focus:border-ns-navy focus:outline-none">
        <option value="">Choose a case manager…</option>
        {(people || []).filter((p) => p.id !== exclude).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
    </label>
  );

  return (
    <Modal label="Move a case manager's work" onClose={onClose} onSubmit={save}>
      <Header title="Move a case manager’s work" onClose={onClose}
        sub="For example when someone is on leave and their patients need follow-up." />
      {result ? (
        <div className="space-y-1 px-5 py-5 text-sm text-gray-700">
          <p><span className="font-semibold">{result.moved_requests}</span> open follow-up{result.moved_requests === 1 ? '' : 's'} moved from {result.from} to {result.to}.</p>
          {result.mode === 'permanent' && <p><span className="font-semibold">{result.moved_patients}</span> patient{result.moved_patients === 1 ? '' : 's'} now have {result.to} as their case manager.</p>}
          <p className="text-xs text-gray-500">{result.to}&rsquo;s bell shows what was handed over. Each request&rsquo;s activity records the move.</p>
        </div>
      ) : (
        <div className="space-y-3 px-5 py-4">
          {!people && !error && <div className="h-10 animate-pulse rounded-lg bg-gray-100" />}
          {people && (<>
            {select(from, setFrom, 'Move work from', null)}
            {select(to, setTo, 'To', from)}
            <fieldset className="space-y-1.5">
              <legend className="mb-2 text-xs font-semibold uppercase tracking-wide text-gray-500">How</legend>
              {MODES.map((m) => (
                <label key={m.key} className={`flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2 ${
                  mode === m.key ? 'border-ns-navy bg-ns-navy/5' : 'border-gray-200'}`}>
                  <input type="radio" name="mode" className="mt-1" checked={mode === m.key} onChange={() => setMode(m.key)} />
                  <span><span className="block text-sm font-medium text-gray-800">{m.label}</span>
                    <span className="block text-xs text-gray-500">{m.hint}</span></span>
                </label>
              ))}
            </fieldset>
          </>)}
          <ErrorLine error={error} />
        </div>
      )}
      <Footer onClose={result ? null : onClose} busy={busy} disabled={!result && !people} label={result ? 'Close' : 'Move work'} />
    </Modal>
  );
}
