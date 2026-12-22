import { Fragment, useCallback, useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { CalendarClock, ChevronDown, ChevronRight, TrendingDown, PhoneCall, ArrowRightLeft, ListTodo, CheckCircle2, AlertTriangle } from 'lucide-react';
import { api } from '../data/api';
import { RiskBadge } from '../components/shared';
import { useRole } from '../context/RoleContext';
import { Activity, DoneDialog, HandOverDialog, MoveWorkDialog, StatusPill, TriesProgress, TryDialog, UrgencyPill } from '../components/followups/shared';
import { ago } from '../components/followups/format';

/**
 * Follow-ups: the case managers' work list (hospital admins can see it and step
 * in). Doctors and hospital nurses ask from a patient's page; a case manager
 * takes the request, calls the patient, books them in the hospital's own
 * system and records the outcome here. See Backend/core/followups.py.
 *
 * Kept deliberately plain: the boxes at the top are the views (click one), each
 * row has one main button, and everything else - notes, the activity trail -
 * opens under the row. Shows what booking needs and nothing of the clinical layer.
 */
/** Where a request stands, as its case manager reads it: an open request on
 *  their own patient is theirs already - nobody else sees it - so it reads
 *  "New", not "Waiting for a case manager". */
function OpenPill({ f, isCaseManager }) {
  if (f.status !== 'open' || !isCaseManager) return <StatusPill f={f} />;
  const [bg, fg, text] = f.my_patient
    ? ['#EBF4FF', '#1B4F8A', 'New · not called yet']
    : ['#FFF7ED', '#B45309', 'Unassigned · any case manager can take it'];
  return (
    <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold"
          style={{ background: bg, color: fg }}>{text}</span>
  );
}

export default function FollowUps() {
  const navigate = useNavigate();
  const { isCaseManager, isManager } = useRole();
  // due: calls due now (case managers) · active: everything to do · overdue (admins) · done
  const [view, setView] = useState('active');
  const tab = view === 'done' ? 'done' : 'active';
  const [data, setData] = useState(null);
  const [counts, setCounts] = useState({});                 // kept across views, so the boxes stay filled
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(null);
  const [doneFor, setDoneFor] = useState(null);
  const [handFor, setHandFor] = useState(null);
  const [tryFor, setTryFor] = useState(null);
  const [callFor, setCallFor] = useState(null);             // row whose "Record a call" choice is open
  const [moving, setMoving] = useState(false);
  // Completed: tick "Only mine" to see just the requests you closed yourself
  // (including ones you closed for a colleague's patient while covering).
  const [onlyMine, setOnlyMine] = useState(false);
  const [shown, setShown] = useState(() => new Set());       // rows with their details open
  const toggle = (id) => setShown((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });

  const load = useCallback(() => {
    api.getFollowUps(tab).then((d) => { setData(d); setCounts((c) => ({ ...c, ...d.counts })); setError(null); })
      .catch((e) => setError(e.message));
  }, [tab]);
  const { key: arrival } = useLocation();
  useEffect(() => { load(); }, [load, arrival]);
  useEffect(() => {
    api.markHandedSeen()
      .then((r) => r?.seen && window.dispatchEvent(new Event('preventra:bell-refresh')))
      .catch(() => {});
  }, [arrival]);
  const pick = (v) => {
    if (v === view) return;
    if ((v === 'done') !== (view === 'done')) setData(null);
    setView(v); setCallFor(null);
  };

  const act = (fn) => async (f) => {
    setBusy(f.id); setError(null);
    try { await fn(f.id); } catch (e) { setError(e.message); }
    setBusy(null); load();
  };
  const take = act(api.takeFollowUp);
  const putBack = act(api.releaseFollowUp);

  const all = data?.items ?? [];
  const items = all
    .filter((i) => view === 'due' ? i.call_due && i.mine : view === 'overdue' ? i.overdue
      : view === 'done' && isCaseManager && onlyMine ? i.closed_by_me : true);

  const box = (key, Icon, label, value, sub, color) => {
    const on = view === key;
    return (
      <button key={key} type="button" onClick={() => pick(key)} aria-pressed={on}
        className="text-left rounded-xl border p-3 transition-colors"
        style={on ? { borderColor: color, background: `${color}0D`, boxShadow: `inset 0 -3px 0 ${color}` }
                  : { borderColor: '#EDF2F7' }}>
        <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider" style={{ color: on ? color : '#718096' }}>
          <Icon size={12} style={{ color }} /> {label}
        </div>
        <div className="font-display text-2xl font-semibold text-gray-800 mt-1 leading-none">{value ?? '–'}</div>
        <div className="text-[11px] text-gray-500 mt-1">{sub}</div>
      </button>
    );
  };
  const toDo = (counts.open ?? 0) + (counts.in_progress ?? 0);

  // The one main button of a row, and the smaller links under it.
  const actions = (f) => {
    if (tab === 'done') return null;
    const othersTook = isCaseManager && f.status === 'in_progress' && !f.mine;
    if (othersTook) return <span className="text-[11px] text-gray-400">{f.taken_by?.name ? `${f.taken_by.name} has it` : 'Taken'}</span>;
    const primary = 'text-xs font-semibold px-3 py-1.5 rounded-lg text-white disabled:opacity-50';
    const link = 'hover:underline disabled:opacity-50';
    return (
      <div className="flex flex-col items-end gap-1.5">
        {/* Only a request several case managers can see (a patient with no case
            manager yet) needs claiming; one on your own patient is already yours. */}
        {f.status === 'open' && isCaseManager && !f.my_patient ? (
          <button type="button" disabled={busy === f.id} onClick={() => take(f)} className={primary}
            style={{ background: 'var(--color-primary)' }}>I&rsquo;ll take it</button>
        ) : f.status === 'open' && !isCaseManager ? (
          <button type="button" onClick={() => setHandFor(f)} className={primary}
            style={{ background: 'var(--color-primary)' }}>Assign to…</button>
        ) : callFor === f.id ? (
          <div className="inline-flex rounded-lg overflow-hidden border border-gray-200">
            <button type="button" onClick={() => { setCallFor(null); setDoneFor(f); }}
              className="text-xs font-semibold px-3 py-1.5 hover:bg-green-50" style={{ color: '#2E7D32' }}>Reached them</button>
            <button type="button" onClick={() => { setCallFor(null); setTryFor(f); }}
              className="text-xs font-semibold px-3 py-1.5 border-l border-gray-200 hover:bg-red-50" style={{ color: '#C62828' }}>Couldn&rsquo;t reach</button>
          </div>
        ) : (
          <button type="button" onClick={() => setCallFor(f.id)} className={`${primary} inline-flex items-center gap-1.5`}
            style={{ background: f.call_due && f.mine ? '#C62828' : 'var(--color-primary)' }}>
            <PhoneCall size={12} /> Record a call
          </button>
        )}
        {(f.status === 'in_progress' || (f.status === 'open' && isCaseManager && f.my_patient)) && (
          <div className="flex gap-3 text-[11px] font-semibold">
            <button type="button" onClick={() => setHandFor(f)} className={link} style={{ color: 'var(--color-primary)' }}>Hand over</button>
            {f.status === 'in_progress' && (
              <button type="button" disabled={busy === f.id} onClick={() => putBack(f)} className={`${link} text-gray-500`}>Put back</button>
            )}
          </div>
        )}
      </div>
    );
  };

  const emptyText = view === 'due' ? 'No calls due right now'
    : view === 'overdue' ? 'Nothing overdue'
    : view === 'done' ? 'Nothing completed yet' : 'No follow-ups waiting';

  return (
    <div className="exec-summary-page">
      <div className="card p-5 md:p-6 animate-fade-up">
        <div className="flex flex-wrap items-start justify-between gap-2 mb-4">
          <div>
            <h2 className="text-base font-semibold text-gray-800 flex items-center gap-2" style={{ fontFamily: 'var(--p-font-display)' }}>
              <CalendarClock size={17} className="text-gray-400" /> Follow-up requests
            </h2>
            <p className="text-xs text-gray-500 mt-0.5 max-w-xl">
              Take a request, call the patient and record the call. Not reached? Try again on another day, at a different
              time of day &mdash; after attempts on 3 days it can be closed as &ldquo;Unable to reach&rdquo;.
              Requests on your own patients are already yours; &ldquo;I&rsquo;ll take it&rdquo; is only for patients with no case manager yet.
            </p>
          </div>
          {isManager && (
            <button type="button" onClick={() => setMoving(true)}
              className="inline-flex items-center gap-2 text-xs font-semibold px-3 py-2 rounded-lg border border-gray-200 text-gray-700 hover:bg-gray-50">
              <ArrowRightLeft size={14} /> Move a case manager&rsquo;s work
            </button>
          )}
        </div>
        <div className="grid gap-3 grid-cols-3">
          {isCaseManager
            ? box('due', PhoneCall, 'Call today', counts.calls_due ?? 0, 'your tries due now', '#C62828')
            : box('overdue', AlertTriangle, 'Overdue', counts.overdue ?? 0, 'open more than 7 days', '#B45309')}
          {box('active', ListTodo, 'To do', toDo,
               `${counts.open ?? 0} not started · ${counts.in_progress ?? 0} in progress`, '#1B4F8A')}
          {box('done', CheckCircle2, 'Completed', counts.done, 'closed requests', '#2E7D32')}
        </div>
      </div>

      <div className="card p-0 overflow-hidden animate-fade-up stagger-2">
        <div className="flex items-center px-4 py-2.5 border-b border-gray-100">
          <span className="text-sm font-semibold text-gray-700">
            {{ due: 'Call today', active: 'To do', overdue: 'Overdue', done: 'Completed' }[view]}
            {data && <span className="ml-1.5 text-gray-400 font-normal">{items.length}</span>}
          </span>
          {view === 'done' && isCaseManager && (
            <label className="ml-auto inline-flex items-center gap-2 text-xs font-medium text-gray-600 cursor-pointer select-none">
              <input type="checkbox" checked={onlyMine} onChange={(e) => setOnlyMine(e.target.checked)} className="accent-blue-700" />
              Only mine
            </label>
          )}
        </div>

        {error && <p className="m-4 rounded-md px-3 py-2 text-sm" style={{ background: '#FFEBEE', color: '#C62828' }}>{error}</p>}
        {!data && !error && <div className="m-4 h-32 rounded-lg bg-gray-100 animate-pulse" />}

        {data && items.length === 0 && (
          <div className="px-4 py-14 text-center">
            <div className="w-10 h-10 rounded-xl mx-auto flex items-center justify-center" style={{ background: '#E8F5E9' }}>
              <CalendarClock size={18} style={{ color: '#2E7D32' }} />
            </div>
            <div className="mt-3 text-sm font-medium text-gray-700">{emptyText}</div>
            {view === 'due' && toDo > 0 && (
              <button type="button" onClick={() => pick('active')} className="mt-1 text-xs font-semibold hover:underline"
                style={{ color: 'var(--color-primary)' }}>See everything to do ({toDo})</button>
            )}
          </div>
        )}

        {items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th aria-label="Details" style={{ width: 28 }} /><th>Patient</th><th>Request</th>
                  <th>{tab === 'active' ? 'Where it stands' : 'Outcome'}</th><th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {items.map((f) => {
                  const open = shown.has(f.id);
                  return (
                    <Fragment key={f.id}>
                    <tr style={f.call_due && f.mine ? { background: '#FFF5F5' } : f.overdue ? { background: '#FFF8F8' } : undefined}>
                      <td>
                        <button type="button" onClick={() => toggle(f.id)} aria-expanded={open}
                          aria-label={open ? 'Hide details' : 'Show details'} className="text-gray-400 hover:text-gray-700">
                          {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                        </button>
                      </td>
                      <td>
                        <div className="flex items-center gap-2">
                          <button type="button" onClick={() => navigate(`/patients/${f.patient_idx}`)}
                            className="font-mono text-xs font-semibold text-gray-700 hover:underline">#{f.patient_idx}</button>
                          <RiskBadge prob={f.dropout_prob ?? 0} />
                        </div>
                        {/* Whose patient: a case manager's list has their own and those with nobody yet. */}
                        <div className="text-[10px] font-semibold mt-0.5 max-w-[200px] truncate"
                             style={{ color: !f.case_manager ? '#B45309' : f.my_patient ? '#2E7D32' : '#1B4F8A' }}>
                          {!f.case_manager ? 'No case manager yet' : f.my_patient ? 'Your patient'
                            : tab === 'done' && f.closed_by_me ? `${f.case_manager.name}'s patient · closed by you`
                            : `${f.case_manager.name}'s patient`}
                        </div>
                      </td>
                      <td className="max-w-[320px]">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <UrgencyPill urgency={f.urgency} />
                          <span className="text-xs text-gray-700">from {f.requested_by.pharmacy || f.requested_by.name}</span>
                          <span className="text-[11px]" style={{ color: f.overdue ? '#C62828' : '#A0AEC0' }}>
                            · {ago(f.requested_at)}{f.overdue ? ' · overdue' : ''}
                          </span>
                        </div>
                        {(f.reason_label || f.pharmacy_reports?.[0]) && (
                          <span className="inline-block mt-1 text-[10px] font-semibold px-1.5 py-0.5 rounded bg-amber-50 text-amber-900">
                            {f.reason_label || `Pharmacy · ${f.pharmacy_reports[0].problem_label}`}
                          </span>
                        )}
                        {f.note && <div className="text-xs text-gray-500 mt-1 truncate">{f.note}</div>}
                      </td>
                      <td>
                        <OpenPill f={f} isCaseManager={isCaseManager} />
                        <TriesProgress f={f} />
                        {tab === 'done' && <div className="text-[11px] text-gray-500 mt-0.5">{f.closed_by_me ? 'Closed by you' : `Closed by ${f.done_by?.name ?? 'someone'}`} · {ago(f.done_at)}</div>}
                      </td>
                      <td className="text-right whitespace-nowrap">{actions(f)}</td>
                    </tr>
                    {open && (
                      <tr>
                        <td />
                        <td colSpan={4} style={{ background: '#F8FAFC' }}>
                          <div className="grid gap-4 md:grid-cols-2 py-2">
                            <div className="text-xs text-gray-600 space-y-1.5">
                              <div className="text-[10px] font-semibold uppercase tracking-wider text-gray-500">Details</div>
                              <div>Care team: {[...f.doctors, ...f.nurses].join(', ') || 'none yet'}</div>
                              {f.note && <div>Note: {f.note}</div>}
                              {f.notes.map((n, i) => <div key={i}>Note: {n.text ?? n.note ?? ''}</div>)}
                              {f.pharmacy_reports?.map((p, i) => <div key={`p${i}`}>Pharmacy reported: {p.problem_label}</div>)}
                              {f.risk_went_down && (
                                <div className="flex items-center gap-1" style={{ color: '#2E7D32' }}><TrendingDown size={11} /> Risk has gone down since the request</div>
                              )}
                              {tab === 'done' && f.outcome_note && <div>Outcome note: {f.outcome_note}</div>}
                            </div>
                            <div>
                              <div className="text-[10px] font-semibold uppercase tracking-wider text-gray-500 mb-2">Activity</div>
                              <Activity items={f.activity} />
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {handFor && <HandOverDialog followup={handFor} onClose={() => setHandFor(null)}
                                  onDone={() => { setHandFor(null); load(); }} />}
      {doneFor && <DoneDialog followup={doneFor} onClose={() => setDoneFor(null)}
                              onDone={() => { setDoneFor(null); load(); window.dispatchEvent(new Event('preventra:bell-refresh')); }} />}
      {tryFor && <TryDialog followup={tryFor} onClose={() => setTryFor(null)}
                            onDone={() => { setTryFor(null); load(); window.dispatchEvent(new Event('preventra:bell-refresh')); }} />}
      {moving && <MoveWorkDialog onClose={() => setMoving(false)}
                                 onDone={() => { setMoving(false); load(); }} />}
    </div>
  );
}
