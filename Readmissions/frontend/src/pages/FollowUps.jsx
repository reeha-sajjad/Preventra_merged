import React, { Fragment, useCallback, useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { CalendarClock, ChevronDown, ChevronRight, PhoneCall, ArrowRightLeft, ListTodo, CheckCircle2,
  AlertTriangle, Bell } from 'lucide-react';
import { getFollowUps, takeFollowUp, releaseFollowUp, markFollowUpReportsSeen, FOLLOWUPS_CHANGED } from '../api';
import { readClaims } from '../api/auth';
import { can, MANAGER_ROLES } from '../roles';
import RiskBadge from '../components/shared/RiskBadge';
import { Activity, DoneDialog, HandOverDialog, MoveWorkDialog, StatusPill, TriesProgress, TryDialog, UrgencyPill,
  appointmentText } from '../components/followups/shared';
import { ago } from '../components/followups/format';

/**
 * Follow-ups: the case managers' work list (hospital admins and the superadmin
 * see the whole hospital's and can step in). Doctors and nurses ask from a
 * patient's page or by replying to a clinical alert, pharmacies report refill
 * problems, and patients ask to be contacted. A case manager's list has their
 * own patients' requests, the ones they hold, and those of patients with no
 * case manager yet (api/followups.visible). The same page as GLP-1's
 * (GLP1/Frontend/src/pages/FollowUps.jsx).
 *
 * Kept deliberately plain: the boxes at the top are the views (click one), each
 * row has one main button, and everything else - notes, the activity trail -
 * opens under the row. Shows what booking needs and nothing of the clinical layer.
 * Completed counts every closed request, all time (the list shows the newest 500).
 */
/** Where a request stands, as its case manager reads it: an open request on
 *  their own patient is theirs already - nobody else sees it - so it reads
 *  "New", not "Waiting for a case manager". */
function OpenPill({ f, isCaseManager }) {
  if (f.status !== 'open' || !isCaseManager) return <StatusPill f={f} />;
  const [cls, text] = f.for_me
    ? ['bg-ns-navy/10 text-ns-navy', 'New · not called yet']
    : ['bg-amber-50 text-amber-700', 'Unassigned · any case manager can take it'];
  return <span className={`inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${cls}`}>{text}</span>;
}

export default function FollowUps() {
  const navigate = useNavigate();
  const me = readClaims();
  const isCaseManager = me?.role === 'case_manager';
  const isManager = can(MANAGER_ROLES);
  // active: everything to do · due: attempts due now (case managers) · overdue (admins) · done
  const [searchParams] = useSearchParams();
  // ?view= opens on one box (Outcomes' "Overdue now" links to ?view=overdue). Read once;
  // 'overdue' is a box for admins only, 'due' for case managers only.
  const [view, setView] = useState(() => {
    const asked = searchParams.get('view');
    if (asked === 'active' || asked === 'done') return asked;
    if (asked === 'overdue' && !isCaseManager) return 'overdue';
    if (asked === 'due' && isCaseManager) return 'due';
    return 'active';
  });
  const tab = view === 'done' ? 'done' : 'active';
  const [data, setData] = useState(null);
  const [counts, setCounts] = useState({});                   // kept across views, so the boxes stay filled
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(null);
  const [doneFor, setDoneFor] = useState(null);
  const [tryFor, setTryFor] = useState(null);
  const [handFor, setHandFor] = useState(null);
  const [callFor, setCallFor] = useState(null);               // row whose "Record a call" choice is open
  const [moving, setMoving] = useState(false);
  // Completed: tick "Only mine" to see just the requests you closed yourself.
  const [onlyMine, setOnlyMine] = useState(false);
  const [shown, setShown] = useState(() => new Set());        // rows with their details open
  const toggle = (id) => setShown((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });

  const load = useCallback(() => {
    getFollowUps(tab).then((d) => { setData(d); setCounts((c) => ({ ...c, ...d.counts })); setError(null); })
      .catch((e) => setError(e.message));
  }, [tab]);
  useEffect(() => { load(); }, [load]);
  // Opening this page clears pharmacy reports and handovers from the bell.
  useEffect(() => { markFollowUpReportsSeen().catch(() => {}); }, []);
  const changed = () => { load(); try { window.dispatchEvent(new Event(FOLLOWUPS_CHANGED)); } catch { /* no window */ } };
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
  const take = act(takeFollowUp);
  const putBack = act(releaseFollowUp);

  const items = (data?.items ?? [])
    .filter((i) => (view === 'due' ? i.call_due && i.mine : view === 'overdue' ? i.overdue
      : view === 'done' && isCaseManager && onlyMine ? i.closed_by_me : true));
  const toDo = (counts.open ?? 0) + (counts.in_progress ?? 0);
  const open = (pid) => navigate(`/patients/${encodeURIComponent(pid)}`);

  const box = (key, Icon, label, value, sub, on, off) => (
    <button key={key} type="button" onClick={() => pick(key)} aria-pressed={view === key}
      className={`rounded-lg border p-3 text-left transition-colors sm:p-4 ${view === key ? on : off}`}>
      <div className="flex items-center gap-1.5 text-xs font-medium sm:text-sm"><Icon size={15} /> {label}</div>
      <div className="mt-1.5 text-2xl font-bold text-gray-900 sm:text-3xl">{value ?? '–'}</div>
      <div className="mt-1 hidden text-xs text-gray-500 sm:block">{sub}</div>
    </button>
  );

  // The one main button of a row, and the smaller links under it.
  const actions = (f) => {
    if (tab === 'done') return null;
    const othersTook = isCaseManager && f.status === 'in_progress' && !f.mine;
    if (othersTook) return <span className="text-[11px] text-gray-500">{f.taken_by?.name} has it</span>;
    const primary = 'whitespace-nowrap rounded-md px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50';
    return (
      <div className="flex flex-col items-end gap-1.5">
        {/* Only a request several case managers can see (a patient with no case
            manager yet) needs claiming; one on your own patient is already yours. */}
        {f.status === 'open' && isCaseManager && !f.for_me ? (
          <button type="button" disabled={busy === f.id} onClick={() => take(f)}
            className={`${primary} bg-ns-navy hover:bg-ns-navy/90`}>I&rsquo;ll take it</button>
        ) : f.status === 'open' && !isCaseManager ? (
          <button type="button" onClick={() => setHandFor(f)} className={`${primary} bg-ns-navy hover:bg-ns-navy/90`}>Assign to…</button>
        ) : callFor === f.id ? (
          <div className="inline-flex overflow-hidden rounded-md border border-gray-300">
            <button type="button" onClick={() => { setCallFor(null); setDoneFor(f); }}
              className="px-3 py-1.5 text-xs font-semibold text-risk-low hover:bg-green-50">Reached them</button>
            <button type="button" onClick={() => { setCallFor(null); setTryFor(f); }}
              className="border-l border-gray-300 px-3 py-1.5 text-xs font-semibold text-risk-high hover:bg-red-50">Couldn&rsquo;t reach</button>
          </div>
        ) : (
          <button type="button" onClick={() => setCallFor(f.id)}
            className={`${primary} inline-flex items-center gap-1.5 ${f.call_due && f.mine ? 'bg-risk-high' : 'bg-ns-navy hover:bg-ns-navy/90'}`}>
            <PhoneCall size={12} /> Record a call
          </button>
        )}
        {(f.status === 'in_progress' || (f.status === 'open' && isCaseManager && f.for_me)) && (
          <div className="flex gap-3 text-[11px] font-semibold">
            <button type="button" onClick={() => setHandFor(f)} className="text-ns-navy hover:underline">Hand over</button>
            {f.status === 'in_progress' && (
              <button type="button" disabled={busy === f.id} onClick={() => putBack(f)}
                className="text-gray-500 hover:underline disabled:opacity-50">Put back</button>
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
    <div className="mx-auto max-w-7xl space-y-6 p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold text-ns-navy">
            <CalendarClock size={24} className="text-gray-400" /> Follow-up requests
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-gray-500">
            Take a request, call the patient and record the call. Not reached? Try again on another day, at a different
            time of day &mdash; after attempts on 3 days it can be closed as &ldquo;Unable to reach&rdquo;.
            Requests on your own patients are already yours; &ldquo;I&rsquo;ll take it&rdquo; is only for patients with no case manager yet.
          </p>
        </div>
        {isManager && (
          <button type="button" onClick={() => setMoving(true)}
            className="inline-flex items-center gap-2 rounded-md border border-gray-300 px-3 py-2 text-sm font-semibold text-gray-700 hover:bg-gray-50">
            <ArrowRightLeft size={15} /> Move a case manager&rsquo;s work
          </button>
        )}
      </div>

      <div className="grid grid-cols-3 gap-3 sm:gap-4">
        {isCaseManager
          ? box('due', PhoneCall, 'Call today', counts.calls_due ?? 0, 'your attempts due now',
                'border-red-300 bg-red-50 text-risk-high', 'border-red-100 bg-white text-risk-high hover:bg-red-50/50')
          : box('overdue', AlertTriangle, 'Overdue', counts.overdue ?? 0, 'open more than 7 days',
                'border-amber-300 bg-amber-50 text-amber-700', 'border-amber-100 bg-white text-amber-700 hover:bg-amber-50/50')}
        {box('active', ListTodo, 'To do', toDo, `${counts.open ?? 0} not started · ${counts.in_progress ?? 0} in progress`,
             'border-ns-navy/40 bg-ns-navy/5 text-ns-navy', 'border-gray-200 bg-white text-ns-navy hover:bg-gray-50')}
        {box('done', CheckCircle2, 'Completed', counts.done, 'closed requests, all time',
             'border-green-300 bg-green-50 text-risk-low', 'border-green-100 bg-white text-risk-low hover:bg-green-50/50')}
      </div>

      <section className="overflow-hidden rounded-xl border border-gray-200 bg-white shadow-sm">
        <div className="border-b border-gray-100 px-4 py-2.5 text-sm font-semibold text-gray-700">
          {{ due: 'Call today', active: 'To do', overdue: 'Overdue', done: 'Completed' }[view]}
          {data && <span className="ml-1.5 font-normal text-gray-400">{items.length}</span>}
          {view === 'done' && isCaseManager && (
            <label className="float-right inline-flex cursor-pointer select-none items-center gap-2 text-xs font-medium text-gray-600">
              <input type="checkbox" checked={onlyMine} onChange={(e) => setOnlyMine(e.target.checked)} className="accent-ns-navy" />
              Only mine
            </label>
          )}
        </div>
        {error && <p className="m-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        {!data && !error && <div className="m-4 h-32 animate-pulse rounded-lg bg-gray-100" />}

        {data && items.length === 0 && (
          <div className="px-4 py-14 text-center">
            <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-xl bg-green-50 text-risk-low">
              <CalendarClock size={18} />
            </div>
            <div className="mt-3 text-sm font-medium text-gray-700">{emptyText}</div>
            {view === 'due' && toDo > 0 && (
              <button type="button" onClick={() => pick('active')} className="mt-1 text-xs font-semibold text-ns-navy hover:underline">
                See everything to do ({toDo})
              </button>
            )}
          </div>
        )}

        {items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-gray-50 text-xs uppercase tracking-wide text-gray-500">
                <tr>
                  <th className="w-8 px-3 py-2.5" aria-label="Details" />
                  <th className="px-4 py-2.5 font-semibold">Patient</th>
                  <th className="px-4 py-2.5 font-semibold">Request</th>
                  <th className="px-4 py-2.5 font-semibold">{tab === 'active' ? 'Where it stands' : 'Outcome'}</th>
                  <th className="px-4 py-2.5" aria-label="Actions" />
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {items.map((f) => {
                  const expanded = shown.has(f.id);
                  return (
                    <Fragment key={f.id}>
                      <tr className={f.call_due && f.mine ? 'bg-red-50/60' : f.overdue ? 'bg-red-50/30' : undefined}>
                        <td className="px-3 py-3 align-top">
                          <button type="button" onClick={() => toggle(f.id)} aria-expanded={expanded}
                            aria-label={expanded ? 'Hide details' : 'Show details'} className="text-gray-400 hover:text-gray-700">
                            {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                          </button>
                        </td>
                        <td className="px-4 py-3 align-top">
                          <div className="flex items-center gap-2">
                            <button type="button" onClick={() => open(f.patient_id)}
                              className="font-semibold text-gray-800 hover:underline">{f.patient_id}</button>
                            {f.risk_band && <RiskBadge riskBand={f.risk_band} size="sm" />}
                          </div>
                          {/* Whose patient: a case manager's list has their own and those with nobody yet. */}
                          <div className={`mt-0.5 max-w-[200px] truncate text-[11px] font-semibold ${
                            !f.case_manager ? 'text-amber-700' : f.for_me ? 'text-risk-low' : 'text-ns-navy'}`}>
                            {!f.case_manager ? 'No case manager yet' : f.for_me ? 'Your patient' : `${f.case_manager}’s patient`}
                          </div>
                        </td>
                        <td className="max-w-[340px] px-4 py-3 align-top">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <UrgencyPill urgency={f.urgency} />
                            <span className="text-xs text-gray-700">from {f.requested_by.pharmacy || f.requested_by.name}</span>
                            <span className={`text-[11px] ${f.overdue ? 'text-risk-high' : 'text-gray-500'}`}>
                              · {ago(f.requested_at)}{f.overdue ? ' · overdue' : ''}
                            </span>
                          </div>
                          {(f.reason_label || f.pharmacy_reports?.[0] || f.patient_requests?.[0]) && (
                            <span className="mt-1 inline-block rounded bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900">
                              {f.reason_label
                                || (f.pharmacy_reports?.[0] ? `Pharmacy · ${f.pharmacy_reports[0].problem_label}`
                                                            : `${f.patient_requests[0].by} · ${f.patient_requests[0].reason_label}`)}
                            </span>
                          )}
                          {f.note && <div className="mt-1 truncate text-xs text-gray-500">{f.note}</div>}
                        </td>
                        <td className="px-4 py-3 align-top">
                          <OpenPill f={f} isCaseManager={isCaseManager} />
                          <TriesProgress f={f} />
                          {tab === 'done' && <div className="mt-0.5 text-[11px] text-gray-500">{f.done_by?.name} · {ago(f.done_at)}</div>}
                        </td>
                        <td className="whitespace-nowrap px-4 py-3 text-right align-top">{actions(f)}</td>
                      </tr>
                      {expanded && (
                        <tr>
                          <td />
                          <td colSpan={4} className="bg-gray-50 px-4 py-3">
                            <div className="grid gap-4 md:grid-cols-2">
                              <div className="space-y-1.5 text-xs text-gray-600">
                                <div className="text-[10px] font-semibold uppercase tracking-wide text-gray-500">Details</div>
                                <div>Care team: {[...f.doctors, ...f.nurses].join(', ') || 'none yet'}</div>
                                {f.source === 'clinical_alert' && (
                                  <div className="inline-flex items-center gap-1"><Bell size={11} /> From an alert reply</div>
                                )}
                                {f.note && <div>Note: {f.note}</div>}
                                {f.notes.map((n, i) => <div key={i}>Note: {n.text}</div>)}
                                {tab === 'done' && f.appointment && <div className="font-medium text-gray-700">Appointment: {appointmentText(f.appointment)}</div>}
                                {tab === 'done' && f.outcome_note && <div>Outcome note: {f.outcome_note}</div>}
                              </div>
                              <div>
                                <div className="mb-2 text-[10px] font-semibold uppercase tracking-wide text-gray-500">Activity</div>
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
      </section>

      {doneFor && <DoneDialog followup={doneFor} onClose={() => setDoneFor(null)}
                              onDone={() => { setDoneFor(null); changed(); }} />}
      {tryFor && <TryDialog followup={tryFor} onClose={() => setTryFor(null)}
                            onDone={() => { setTryFor(null); changed(); }} />}
      {handFor && <HandOverDialog followup={handFor} onClose={() => setHandFor(null)}
                                  onDone={() => { setHandFor(null); changed(); }} />}
      {moving && <MoveWorkDialog onClose={() => setMoving(false)}
                                 onDone={() => { setMoving(false); changed(); }} />}
    </div>
  );
}
