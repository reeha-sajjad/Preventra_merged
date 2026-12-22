import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Target, AlertCircle, BellRing, Timer, CalendarClock, PhoneOff, ClipboardCheck, HeartHandshake, Users,
  MessageSquareText, Flag, Info, Brain, ShieldCheck, Wallet,
} from 'lucide-react';
import { getOutcomes } from '../api';
import SourceNote from '../components/shared/SourceNote';
import { can, SOURCE_ROLES } from '../roles';

/**
 * Outcomes (api/outcomes.py): did the care team act on what Preventra told
 * them, and did fewer patients come back? Acting on it - alerts, follow-ups,
 * staying in touch, discharge plans - over a chosen period; readmissions
 * observed against what the discharge scores expected, and who came back - by
 * patient, condition and last readings, every group of fewer than 11 withheld
 * by the server. For hospital admins, case managers and the superadmin. Counts
 * over the caller's patients only. "What it saves" prices each readmission by the
 * diagnosis (api/roi_model.py) and projects it with three sliders. Sources,
 * method notes, caveats and every simulated/demo mention show for SOURCE_ROLES
 * (the superadmin) only.
 */
const hours = (h) => (h === null || h === undefined ? '—' : h < 1 ? `${Math.round(h * 60)} min` : h < 48 ? `${h} h` : `${Math.round(h / 24)} days`);
const pct = (n, d) => (d ? `${Math.round((100 * n) / d)}%` : '—');
const rate = (r) => (r === null || r === undefined ? '—' : `${r}%`);
const plural = (n, word) => `${(n ?? 0).toLocaleString()} ${word}${n === 1 ? '' : 's'}`;
const shown = (n) => (n === null || n === undefined ? 'fewer than 11' : n.toLocaleString());
// "N of them were simulated by the demo setup script", for a source note.
const sim = (n, what) => (n ? ` ${n.toLocaleString()} ${what} simulated by the demo setup script and labeled “Demo data (simulated)”.` : '');
const usd = (v) => (v === null || v === undefined ? '—' : `${v < 0 ? '−' : ''}$${Math.abs(Math.round(v)).toLocaleString('en-US')}`);
const usdShort = (v) => new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 2 }).format(v);
const sharePct = (x) => `${(100 * x).toFixed(1)}%`;
const oneDecimal = (v) => `${v < 0 ? '−' : ''}${Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`;
const HIDDEN = {
  small: 'Fewer than 11 patients - hidden',
  complement: 'Hidden so the smaller group beside it cannot be worked out',
};

function Tile({ icon, label, value, sub, tone = 'gray', to }) {
  const Icon = icon;
  const tones = {
    gray: 'bg-gray-50 border-gray-100 text-gray-600',
    red: 'bg-red-50/50 border-red-100 text-red-700',
    amber: 'bg-amber-50/50 border-amber-100 text-amber-800',
    green: 'bg-green-50/40 border-green-100 text-green-800',
  };
  const body = (
    <>
      <div className="flex items-center gap-2 text-sm font-medium"><Icon size={17} /> <span>{label}</span></div>
      <div className="mt-2 text-3xl font-bold text-gray-900">{value}</div>
      {sub && <div className="mt-1 text-xs text-gray-600">{sub}</div>}
    </>
  );
  const cls = `block rounded-lg border p-4 ${tones[tone]}`;
  return to ? <Link to={to} className={`${cls} transition-shadow hover:border-gray-300 hover:shadow-sm`}>{body}</Link>
    : <div className={cls}>{body}</div>;
}

function Section({ title, sub, source, children }) {
  const showSources = can(SOURCE_ROLES);
  return (
    <section className="space-y-3">
      <div>
        <div className="flex items-center gap-1.5">
          <h2 className="text-base font-semibold text-ns-navy">{title}</h2>
          {source && showSources && <SourceNote label={`Where the “${title}” numbers come from`}>{source}</SourceNote>}
        </div>
        {sub && <p className="text-sm text-gray-600">{sub}</p>}
      </div>
      {children}
    </section>
  );
}

function Bar({ label, count, total, tone = 'bg-ns-navy/70' }) {
  const width = total ? Math.round((100 * count) / total) : 0;
  return (
    <li>
      <div className="flex justify-between text-sm"><span className="text-gray-700">{label}</span>
        <span className="font-semibold text-gray-900">{count.toLocaleString()} <span className="font-normal text-gray-500">· {pct(count, total)}</span></span></div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-gray-100"><div className={`h-full rounded-full ${tone}`} style={{ width: `${width}%` }} /></div>
    </li>
  );
}

export default function Outcomes() {
  const [days, setDays] = useState(30);
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  // The three "What it saves" controls: what was typed into "Discharges a year" (null: the default), the
  // Readmission reduction in whole percent (null: the server's default) and the Delivery cost per patient in
  // dollars (null: the server's default). Kept here so changing the period does not reset them.
  const [annual, setAnnual] = useState(null);
  const [effectPct, setEffectPct] = useState(null);
  const [deliveryCost, setDeliveryCost] = useState(null);
  const what = { annual, setAnnual, effectPct, setEffectPct, deliveryCost, setDeliveryCost };

  useEffect(() => {
    let live = true;
    getOutcomes(days).then((d) => { if (live) setData(d); }).catch((e) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [days]);

  return (
    <div className="mx-auto max-w-7xl space-y-8 p-4 sm:p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-semibold text-ns-navy">
            <Target size={24} className="text-gray-400" /> Outcomes
          </h1>
          <p className="mt-1 text-sm text-gray-600">How the care team acted on what Preventra flagged, and how many patients came back.</p>
        </div>
        <div role="group" aria-label="Period" className="inline-flex rounded-lg border border-gray-200 bg-white p-0.5">
          {(data?.periods || [7, 30, 90]).map((d) => (
            <button key={d} type="button" aria-pressed={days === d}
              onClick={() => { if (d !== days) { setData(null); setError(null); setDays(d); } }}
              className={`rounded-md px-3 py-1.5 text-sm font-medium ${days === d ? 'bg-ns-navy text-white' : 'text-gray-700 hover:bg-gray-50'}`}>
              {d} days
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div className="flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-red-800">
          <AlertCircle size={20} className="mt-0.5 shrink-0" />
          <div><div className="font-semibold">The outcomes couldn’t load</div><div className="mt-0.5 text-sm">{error}</div></div>
        </div>
      )}
      {!data && !error && (
        <div className="grid animate-pulse gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[...Array(8)].map((_, i) => <div key={i} className="h-28 rounded-lg bg-gray-100" />)}
        </div>
      )}
      {data && <Body data={data} what={what} />}
    </div>
  );
}

function Body({ data, what }) {
  const { alerts: a, followups: f, contact: c, discharge_planning: p, readmissions: r } = data;
  const showSources = can(SOURCE_ROLES);
  return (
    <>
      <Section title="Acting on alerts" sub={`Clinical alerts raised in the last ${data.days} days.`}
        source={`Clinical alerts raised by Preventra’s early-warning forecast over each patient’s weekly readings (nightly, and at once after a check-in), routed to a doctor and acknowledged, answered or dismissed in the Clinician Console. Only alerts raised within a patient’s 30 days (plus a week) count.${sim(a.simulated, 'of them were')}`}>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Tile icon={BellRing} label="Alerts raised" value={a.raised.toLocaleString()}
            sub={`${a.unrouted ? `${a.unrouted} with no doctor to route to` : 'all routed to a doctor'}${showSources && a.simulated > 0 ? ` · ${a.simulated.toLocaleString()} simulated for the demo` : ''}`} tone={a.unrouted ? 'amber' : 'gray'} />
          <Tile icon={ClipboardCheck} label="Acknowledged" value={pct(a.acknowledged, a.raised)}
            sub={`${a.acknowledged.toLocaleString()} of ${a.raised.toLocaleString()}`} />
          <Tile icon={Timer} label="Time to acknowledge" value={hours(a.median_hours_to_acknowledge)} sub="median" />
          <Tile icon={MessageSquareText} label="Answered by a clinician" value={pct(a.answered, a.raised)}
            sub={`median ${hours(a.median_hours_to_answer)} after the alert`} />
        </div>
      </Section>

      <Section title="Follow-ups" sub={`Requests made in the last ${data.days} days, and how they ended.`}
        source={`Follow-up requests made in Preventra - by a doctor or nurse, from a reply to an alert, by a pharmacy or by the patient - and how a case manager closed them.${sim(f.simulated, 'of them were')}`}>
        <div className="grid gap-4 lg:grid-cols-3">
          <div className="grid gap-4 sm:grid-cols-2 lg:col-span-2">
            <Tile icon={CalendarClock} label="Requested" value={f.requested.toLocaleString()}
              sub={`${f.done.toLocaleString()} done${f.median_days_to_done === null ? '' : ` · median ${plural(f.median_days_to_done, 'day')}`}${showSources && f.simulated > 0 ? ` · ${f.simulated.toLocaleString()} simulated` : ''}`}
              to="/follow-ups" />
            <Tile icon={AlertCircle} label="Open for over a week" value={f.overdue.toLocaleString()}
              tone={f.overdue ? 'red' : 'green'} sub={f.overdue ? 'waiting on a case manager' : 'none waiting'} to="/follow-ups" />
          </div>
          <section className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
            <h3 className="text-sm font-semibold text-gray-900">How they ended</h3>
            <ul className="mt-3 space-y-2.5">
              {f.outcomes.map((o) => <Bar key={o.key} label={o.label} count={o.count} total={f.done}
                tone={o.key === 'unreachable' ? 'bg-red-600/70' : 'bg-ns-navy/70'} />)}
            </ul>
            {!f.done && <p className="mt-2 text-sm text-gray-500">None finished in this period.</p>}
          </section>
        </div>
      </Section>

      <Section title="Staying in touch" sub={`Patients inside their 30 days now, and the check-ins sent from home in the last ${data.days} days.`}
        source={`In their 30 days now and Readings overdue after warning signs: the weekly readings Preventra holds for each patient, checked against the calendar. Check-ins sent from home and Check-ins flagged urgent: sent by patients and caretakers from the Preventra app.${c.monitored_simulated ? ` ${c.monitored_simulated.toLocaleString()} of the patients being monitored have readings from Preventra’s weekly monitoring simulator, not from the patient.` : ''}${c.checkins_simulated ? ` ${c.checkins_simulated.toLocaleString()} check-ins simulated by the demo setup script are not counted.` : ''}`}>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Tile icon={Users} label="In their 30 days now" value={c.monitored_now.toLocaleString()}
            sub={showSources ? 'inside the 30-day window today' : null} />
          <Tile icon={PhoneOff} label="Readings overdue after warning signs" value={c.overdue_now.toLocaleString()} tone={c.overdue_now ? 'red' : 'green'}
            sub={showSources ? 'no readings for over 9 days after warning signs' : null} to="/patients?trend=NeedsAttention" />
          <Tile icon={MessageSquareText} label="Check-ins sent from home" value={c.checkins.toLocaleString()}
            sub={showSources ? `from ${plural(c.checkin_patients, 'patient')} · ${c.by_caretaker ? `${c.by_caretaker.toLocaleString()} sent by a caretaker` : 'none sent by a caretaker'}${showSources && c.checkins_simulated ? ` · ${c.checkins_simulated.toLocaleString()} simulated for the demo, not counted` : ''}` : null} />
          <Tile icon={Flag} label="Check-ins flagged urgent" value={c.with_red_flags.toLocaleString()}
            tone={c.with_red_flags ? 'amber' : 'gray'} sub={showSources ? 'each raised an alert at once' : null} />
        </div>
      </Section>

      {data.mental_health && <MentalHealth m={data.mental_health} days={data.days} />}

      <Section title="Discharge planning" sub={`Patients discharged in the last ${data.days} days.`}
        source={`Discharge checklists and social-needs answers recorded in Preventra by the care team; some items tick themselves once a caretaker or pharmacy is on file. Discharges come from the patient list.${sim(p.simulated, 'checklists were')}`}>
        <div className="grid gap-4 lg:grid-cols-3">
          <div className="grid gap-4 sm:grid-cols-3 lg:col-span-2">
            <Tile icon={ClipboardCheck} label="Plan complete" value={pct(p.complete, p.discharges)}
              sub={`${p.complete} of ${p.discharges.toLocaleString()} discharges${showSources && p.simulated > 0 ? ` · ${p.simulated.toLocaleString()} simulated` : ''}`} />
            <Tile icon={CalendarClock} label="Follow-up booked" value={pct(p.followup_booked, p.discharges)}
              sub="ticked on the discharge plan" />
            <Tile icon={HeartHandshake} label="Social needs asked" value={pct(p.screened, p.discharges)}
              sub={`${p.with_needs} with at least one need`} />
          </div>
          <section className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
            <h3 className="text-sm font-semibold text-gray-900">Needs found</h3>
            <p className="text-xs text-gray-500">Share of the patients who were asked</p>
            {p.needs.length ? (
              <ul className="mt-3 space-y-2.5">
                {p.needs.map((n) => <Bar key={n.key} label={n.label} count={n.count} total={p.screened} tone="bg-amber-600/70" />)}
              </ul>
            ) : <p className="mt-2 text-sm text-gray-500">{p.screened ? 'None found.' : 'Not asked for anyone yet.'}</p>}
          </section>
        </div>
      </Section>

      <Readmissions r={r} />

      {data.savings && <Savings s={data.savings} what={what} />}

      {data.readmission_detail && <ReadmissionDetail d={data.readmission_detail} />}
    </>
  );
}

/**
 * A labeled slider with its current value shown beside the label. `children` go under it
 * (the typed-number box of "Discharges a year").
 */
function RangeField({ id, label, min, max, step, value, onChange, valueText, display, minLabel, maxLabel, list, hint, children }) {
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between gap-3">
        <label htmlFor={id} className="text-sm font-medium text-gray-700">{label}</label>
        <output htmlFor={id} className="text-sm font-semibold tabular-nums text-gray-900">{display}</output>
      </div>
      <input id={id} type="range" min={min} max={max} step={step} value={value} list={list}
        aria-valuetext={valueText} onChange={(e) => onChange(Number(e.target.value))}
        className="w-full rounded accent-ns-navy focus:outline-none focus-visible:ring-2 focus-visible:ring-ns-navy/40" />
      <div className="flex justify-between text-xs text-gray-500"><span>{minLabel}</span><span>{maxLabel}</span></div>
      {children}
      {hint && <p className="text-xs text-gray-600">{hint}</p>}
    </div>
  );
}

// How a row's cost per readmission was found: by the body system of its patients' diagnoses, or the national average.
function PricedBy({ share }) {
  if (!can(SOURCE_ROLES)) return null;
  const text = share <= 0 ? 'by body system (AHRQ)' : share >= 1 ? 'national average'
    : `${Math.min(99, Math.max(1, Math.round(share * 100)))}% at national average`;
  return <div className="text-xs font-normal text-gray-500">{text}</div>;
}

const TABLE = 'min-w-full text-sm';
const HEAD = 'bg-gray-50 text-left text-xs font-semibold uppercase tracking-wide text-gray-600';
const NUM = 'px-4 py-2.5 text-right tabular-nums text-gray-800';

const fixed = (v, d) => v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
// A count of readmissions for the break-even line: whole, but one decimal when it would round to 0
// while above it, so it never reads "0 of 3"; "under 0.1" below that.
const readmissionsShown = (v, d = 0) => (v > 0 && v < 0.05 ? 'under 0.1' : fixed(v, v > 0 && v < 0.5 ? Math.max(d, 1) : d));

/**
 * The break-even line under the projected tiles, in readmissions a year. Pays / doesn't follows the
 * Net tile's own sign (net >= 0), so the line and the tile never disagree. Null when there is nothing
 * to break even: no cost model, or no discharges.
 */
function breakEvenLine({ breakEven, expectedTotal, avoided, effectPct, net, maxEffect }) {
  if (breakEven === null || !(expectedTotal > 0)) return null;
  if (breakEven === 0) return 'Costs nothing to deliver, so it pays for itself at any reduction.';
  const pays = net >= 0;
  if (!pays && breakEven > maxEffect) return `Doesn’t pay for itself even at ${Math.round(maxEffect * 100)}% fewer readmissions.`;
  const needed = breakEven * expectedTotal;
  // Falling short but the two counts print alike: add decimals until they differ.
  let d = 0;
  while (!pays && d < 2 && readmissionsShown(needed, d) === readmissionsShown(avoided, d)) d += 1;
  const first = `Breaks even at ${readmissionsShown(needed, d)} of ${readmissionsShown(expectedTotal)} readmissions prevented (${(breakEven * 100).toFixed(1)}%). `;
  // Still alike at 2 decimals: a hair short, so say that instead of printing the same number twice.
  if (!pays && readmissionsShown(needed, d) === readmissionsShown(avoided, d)) return `${first}At ${effectPct}% it falls just short, so it costs more than it saves.`;
  return `${first}At ${effectPct}% it prevents ${readmissionsShown(avoided, d)}, so it ${pays ? 'pays for itself' : 'costs more than it saves'}.`;
}

/**
 * The projection: the three sliders, what they give, and the by-diagnosis table. Needs the by-diagnosis
 * payload and slider bounds, which an API deployed before them does not send - then it shows nothing.
 */
function Projected({ s, what, dc }) {
  const p = s.projected;
  const money = s.costs_shown;
  const showSources = can(SOURCE_ROLES);
  if (!p.by_group || !p.annual_range || !p.effect_range) return null;
  const ar = p.annual_range;
  const er = p.effect_range;
  const dr = p.delivery_cost_range_usd;                     // undefined without money
  const typed = what.annual ?? String(p.default_annual_discharges);
  const n = Math.min(ar.input_max, Math.max(0, Math.floor(Number(typed) || 0)));
  const effectPct = what.effectPct ?? Math.round(er.default * 100);
  const effect = effectPct / 100;
  const groups = p.by_group.map((g) => {
    const expected = n * p.readmission_rate * g.high_share_of_readmissions;
    const avoided = expected * effect;
    return { ...g, expected, avoided, gross: money ? avoided * g.cost_usd : null };
  });
  const avoided = groups.reduce((t, g) => t + g.avoided, 0);
  const expectedTotal = groups.reduce((t, g) => t + g.expected, 0);
  const gross = money ? groups.reduce((t, g) => t + g.gross, 0) : null;
  const delivery = money ? n * p.high_share_of_discharges * dc : null;
  const net = money ? gross - delivery : null;
  const weighted = groups.reduce((t, g) => t + g.high_share_of_readmissions * (g.cost_usd || 0), 0);
  const breakEven = money && weighted > 0 ? (p.high_share_of_discharges * dc) / (p.readmission_rate * weighted) : null;
  const breakEvenText = money ? breakEvenLine({ breakEven, expectedTotal, avoided, effectPct, net, maxEffect: er.max }) : null;
  const minGroup = s.measured.min_group;
  const sourceName = (key) => s.sources.find((x) => x.key === key)?.source;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 pt-2">
        <h3 className="text-sm font-semibold text-gray-900">{showSources ? 'Projected from published evidence' : 'Projected'}</h3>
        <span className="rounded-full bg-gray-100 px-2 text-xs font-medium text-gray-700">Estimate</span>
      </div>
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-3">
          <RangeField id="effect-slider" label="Readmission reduction"
            min={Math.round(er.min * 100)} max={Math.round(er.max * 100)} step={Math.round(er.step * 100)}
            value={effectPct} onChange={what.setEffectPct} list="effect-scenarios"
            display={`${effectPct}% fewer readmissions`} valueText={`${effectPct}% fewer readmissions`}
            minLabel={`${Math.round(er.min * 100)}%`} maxLabel={`${Math.round(er.max * 100)}%`} />
          <datalist id="effect-scenarios">
            {p.scenarios.map((sc) => <option key={sc.key} value={Math.round(sc.effect * 100)} label={sc.label} />)}
          </datalist>
          <div role="group" aria-label={showSources ? 'Published scenarios' : 'Scenarios'} className="flex flex-wrap gap-2">
            {p.scenarios.map((sc) => {
              const scPct = Math.round(sc.effect * 100);
              const on = effectPct === scPct;
              return (
                <button key={sc.key} type="button" aria-pressed={on} onClick={() => what.setEffectPct(scPct)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-ns-navy/40 ${on ? 'bg-ns-navy text-white' : 'border border-[color:var(--p-line-strong)] text-gray-700 hover:bg-gray-50'}`}>
                  {sc.label} · {scPct}%
                </button>
              );
            })}
          </div>
          {showSources && (
            <ul className="space-y-0.5 text-xs text-gray-600">
              {p.scenarios.map((sc) => (
                <li key={sc.key} className={effectPct === Math.round(sc.effect * 100) ? 'font-semibold' : ''}>
                  {sc.label}, {Math.round(sc.effect * 100)}%: {sc.basis} ({sourceName(sc.source)})
                </li>
              ))}
            </ul>
          )}
        </div>
        <RangeField id="annual-discharges-slider" label="Discharges a year"
          min={ar.min} max={ar.max} step={ar.step} value={Math.min(ar.max, n)} onChange={(v) => what.setAnnual(String(v))}
          display={n.toLocaleString()} valueText={`${n.toLocaleString()} discharges a year`}
          minLabel={ar.min.toLocaleString()} maxLabel={ar.max.toLocaleString()}
          hint={n > ar.max ? `The slider stops at ${ar.max.toLocaleString()}; type a larger number in the box.` : null}>
          <input id="annual-discharges" type="number" inputMode="numeric" min={ar.min} max={ar.input_max} step="100"
            value={typed} onChange={(e) => what.setAnnual(e.target.value)} aria-label="Discharges a year, typed"
            className="w-32 rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm tabular-nums focus:outline-none focus-visible:ring-2 focus-visible:ring-ns-navy/40" />
        </RangeField>
        {money && dr && (
          <RangeField id="delivery-cost-slider" label="Delivery cost per patient"
            min={dr.min} max={dr.max} step={dr.step} value={Math.min(dr.max, dc)} onChange={what.setDeliveryCost}
            display={usd(dc)} valueText={`${usd(dc)} per patient`}
            minLabel={usd(dr.min)} maxLabel={usd(dr.max)}
            hint={showSources
              ? `Applies to the projection below and to the measured delivery cost and net above. Default ${usd(p.delivery_cost_usd)}: Preventra’s itemized estimate - use your own.`
              : `Applies to the projection below and to the measured delivery cost and net above. Default ${usd(p.delivery_cost_usd)}.`} />
        )}
      </div>
      {showSources ? (
        <p className="text-sm text-gray-700">
          National readmission rate {(p.readmission_rate * 100).toFixed(1)} per 100 discharges.{' '}
          {p.high_share_basis === 'hospital'
            ? `The High band holds ${sharePct(p.high_share_of_readmissions)} of the readmissions this hospital’s discharge scores expect, and ${sharePct(p.high_share_of_discharges)} of its ${p.scored_discharges.toLocaleString()} scored discharges.`
            : `This hospital has no scored discharges yet, so the High band’s share comes from Preventra internal testing on historical hospital records (${sharePct(p.high_share_of_readmissions)} of readmissions, ${sharePct(p.high_share_of_discharges)} of discharges). Per-diagnosis figures appear once this hospital has scored discharges.`}
          {money && p.high_share_basis === 'hospital' && ' Each readmission is priced by the body system of the patient’s diagnosis (table below).'}
        </p>
      ) : p.high_share_basis !== 'hospital' && (
        <p className="text-sm text-gray-700">Per-diagnosis figures appear once this hospital has scored discharges.</p>
      )}
      {/* One short line is announced as a slider moves, not every tile. */}
      <p className="sr-only" aria-live="polite">
        {effectPct}% fewer readmissions: {oneDecimal(avoided)} readmissions avoided a year
        {money ? `, ${usd(gross)} readmission cost avoided, net ${usd(net)}` : ''}.
      </p>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile icon={ShieldCheck} label="Readmissions avoided a year" value={oneDecimal(avoided)}
          sub={showSources ? `${oneDecimal(expectedTotal)} expected among High-band patients` : null} tone="green" />
        {money && (
          <>
            <Tile icon={Wallet} label="Readmission cost avoided" value={usd(gross)} sub={showSources ? usdShort(gross) : null} />
            <Tile icon={Users} label="Delivery cost" value={usd(delivery)}
              sub={showSources ? `${sharePct(p.high_share_of_discharges)} of ${n.toLocaleString()} discharges × ${usd(dc)}` : null} />
            <Tile icon={Target} label="Net" value={usd(net)} tone={net < 0 ? 'red' : 'green'}
              sub={showSources ? (net < 0 ? 'costs more than it saves' : 'after delivery cost') : null} />
          </>
        )}
      </div>
      {breakEvenText && <p className="text-sm text-gray-700">{breakEvenText}</p>}
      <h4 className="text-sm font-semibold text-gray-900">By diagnosis, projected</h4>
      {groups.length ? (
        <div className="overflow-x-auto rounded-xl border border-gray-200 bg-white shadow-sm">
          <table className={TABLE}>
            <thead className={HEAD}>
              <tr>
                <th scope="col" className="px-4 py-3">Diagnosis group</th>
                <th scope="col" className="px-4 py-3 text-right">High-band share of discharges</th>
                <th scope="col" className="px-4 py-3 text-right">High-band readmissions expected a year</th>
                <th scope="col" className="px-4 py-3 text-right">Avoided a year</th>
                {money && <th scope="col" className="px-4 py-3 text-right">Cost per readmission</th>}
                {money && <th scope="col" className="px-4 py-3 text-right">Cost avoided</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {groups.map((g) => (
                <tr key={g.key}>
                  <th scope="row" className="px-4 py-2.5 text-left font-medium text-gray-900">
                    {g.label}
                    {g.key === 'other' && (
                      <div className="text-xs font-normal text-gray-500">
                        Includes {g.groups.map((x) => x.label).join(', ')}: each fewer than {minGroup} High-band discharges, or hidden with them so they cannot be worked out from the total.
                      </div>
                    )}
                  </th>
                  <td className={NUM}>{sharePct(g.high_share_of_discharges)}</td>
                  <td className={NUM}>{oneDecimal(g.expected)}</td>
                  <td className={NUM}>{oneDecimal(g.avoided)}</td>
                  {money && <td className={NUM}>{usd(g.cost_usd)}<PricedBy share={g.national_share} /></td>}
                  {money && <td className={NUM}>{usd(g.gross)}</td>}
                </tr>
              ))}
              {!(groups.length === 1 && groups[0].key === 'all') && (
                <tr className="font-semibold">
                  <th scope="row" className="px-4 py-2.5 text-left text-gray-900">All</th>
                  <td className={NUM}>{sharePct(p.high_share_of_discharges)}</td>
                  <td className={NUM}>{oneDecimal(expectedTotal)}</td>
                  <td className={NUM}>{oneDecimal(avoided)}</td>
                  {money && <td className={NUM}>—</td>}
                  {money && <td className={NUM}>{usd(gross)}</td>}
                </tr>
              )}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-sm text-gray-700">No High-band discharges among this hospital’s scored discharges, so nothing is projected.</p>
      )}
      {showSources && (
        <p className="text-xs text-gray-600">
          An estimate from published national averages, all payers{money ? `, in ${p.usd_price_year} dollars` : ''} - not this hospital’s own figures.
        </p>
      )}
    </>
  );
}

/**
 * What it saves (api/outcomes.py savings): the readmissions avoided and what they
 * are worth, by diagnosis. Measured at this hospital, and projected from published
 * evidence with three sliders - Readmission reduction, Discharges a year and
 * Delivery cost per patient - whose arithmetic is roi_model.projected_by_group and
 * break_even_effect. Each readmission is priced by the body system of the patient's
 * diagnosis (AHRQ HCUP). The server leaves every dollar figure out for a role that
 * cannot see costs (`costs_shown`), so this page only formats what arrives.
 */
function Savings({ s, what }) {
  const m = s.measured;
  const p = s.projected;
  const money = s.costs_shown;
  const showSources = can(SOURCE_ROLES);
  const dc = money ? (what.deliveryCost ?? p.delivery_cost_usd) : null;
  const sliders = Boolean(p.by_group && p.annual_range && p.effect_range);      // an older API sends neither
  const mDelivery = money && m.gross_usd !== undefined ? m.known * dc : null;
  const mNet = mDelivery === null ? null : m.gross_usd - mDelivery;
  const note = 'flex gap-2 rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-700';
  return (
    <Section title="What it saves"
      sub={showSources
        ? 'Readmissions avoided, and what they are worth, by diagnosis: measured from this hospital’s outcomes, and projected from published evidence.'
        : 'Readmissions avoided, and what they are worth, by diagnosis.'}
      source="Measured: every discharge with a known 30-day outcome here, against what its discharge score expected, split by diagnosis group. Projected: published averages (AHRQ HCUP 2016-2020 rates; Leppin 2014; Project RED 2009), this hospital’s discharge scores, and each readmission priced by the body system of the patient’s principal diagnosis (AHRQ HCUP 2020) where the code allows, otherwise the national average. Sources are listed at the end of this section.">
      <h3 className="text-sm font-semibold text-gray-900">Measured at this hospital</h3>
      {showSources && m.demo > 0 && (
        <p className={note}>
          <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
          <span>
            {m.demo.toLocaleString()} of these outcomes are simulated demo data
            {m.demo_effect !== null && m.demo_effect !== undefined ? `, drawn ${Math.round(m.demo_effect * 100)}% below expected` : ''}
            {' '}- this shows how the section reads, not a result.
          </span>
        </p>
      )}
      {!m.enough ? (
        <p className={note}>
          <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
          <span>
            Measured savings appear once at least {m.min_group} discharges have a known 30-day outcome - from the hospital’s
            records or recorded by the care team. So far: {m.known.toLocaleString()}.
          </span>
        </p>
      ) : m.avoided <= 0 ? (
        <p className={note}>
          <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
          <span>
            No readmissions avoided were measured: {m.observed.toLocaleString()} of {m.known.toLocaleString()} discharges came
            back, against {m.expected} expected from their discharge scores - as many or more than expected.
          </span>
        </p>
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Tile icon={ShieldCheck} label="Readmissions avoided" value={m.avoided}
              sub={showSources ? `${m.expected} expected · ${m.observed} came back · ${m.known.toLocaleString()} discharges` : null} tone="green" />
            {money && m.gross_usd !== undefined && (
              <>
                <Tile icon={Wallet} label="Readmission cost avoided" value={usd(m.gross_usd)}
                  sub={showSources ? 'each readmission priced by its diagnosis' : null} />
                <Tile icon={Users} label="Delivery cost" value={usd(mDelivery)}
                  sub={showSources ? `${m.known.toLocaleString()} patients × ${usd(dc)}${sliders ? ' - set below' : ''}` : null} />
                <Tile icon={Target} label="Net" value={usd(mNet)} tone={mNet < 0 ? 'red' : 'green'}
                  sub={showSources ? (mNet < 0 ? 'cost more than it saved' : 'after delivery cost') : null} />
              </>
            )}
          </div>
          {money && m.gross_usd === undefined && (
            <p className={note}>
              <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
              <span>
                The readmissions avoided were in diagnosis groups that cost less per readmission than the groups where more
                came back than expected, so no cost avoided is shown.
              </span>
            </p>
          )}
        </>
      )}
      {m.enough && (m.by_group?.length > 0 || m.other) && (
        <>
          <div className="flex items-center gap-1.5">
            <h4 className="text-sm font-semibold text-gray-900">By diagnosis</h4>
            {showSources && (
              <SourceNote label="Where the measured by-diagnosis figures come from">
                Each discharge’s plan group, from its principal diagnosis. Expected is the mean discharge score; came back is the known 30-day outcome. A group of fewer than {m.min_group} known outcomes is shown only together with others, so no single small group can be read off the table.
              </SourceNote>
            )}
          </div>
          {!m.by_group?.length && (
            <p className="text-sm text-gray-700">Too few known outcomes to show any diagnosis group on its own, so they are shown together.</p>
          )}
          <div className="overflow-x-auto rounded-xl border border-gray-200 bg-white shadow-sm">
            <table className={TABLE}>
              <thead className={HEAD}>
                <tr>
                  <th scope="col" className="px-4 py-3">Diagnosis group</th>
                  <th scope="col" className="px-4 py-3 text-right">Outcome known</th>
                  <th scope="col" className="px-4 py-3 text-right">Expected</th>
                  <th scope="col" className="px-4 py-3 text-right">Came back</th>
                  <th scope="col" className="px-4 py-3 text-right">Avoided</th>
                  {money && <th scope="col" className="px-4 py-3 text-right">Cost per readmission</th>}
                  {money && <th scope="col" className="px-4 py-3 text-right">Cost avoided</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {[...(m.by_group || []), ...(m.other ? [m.other] : []), { key: 'all', label: 'All', ...m, cost_usd: null }].map((g) => (
                  <tr key={g.key} className={g.key === 'all' ? 'font-semibold' : ''}>
                    <th scope="row" className="px-4 py-2.5 text-left font-medium text-gray-900">
                      {g.label}
                      {g.key === 'other' && (
                        <div className="text-xs font-normal text-gray-500">
                          Includes {g.groups.map((x) => x.label).join(', ')}: each fewer than {m.min_group} known outcomes, or hidden with them so they cannot be worked out from the total.
                        </div>
                      )}
                    </th>
                    <td className={NUM}>{g.known.toLocaleString()}</td>
                    <td className={NUM}>{oneDecimal(g.expected)}</td>
                    <td className={NUM}>{g.observed.toLocaleString()}</td>
                    <td className={NUM}>{oneDecimal(g.avoided)}</td>
                    {money && (
                      <td className={NUM}>
                        {g.cost_usd === null || g.cost_usd === undefined ? '—' : <>{usd(g.cost_usd)}<PricedBy share={g.national_share} /></>}
                      </td>
                    )}
                    {money && <td className={NUM}>{g.gross_usd !== undefined ? usd(g.gross_usd) : <span className="text-xs font-normal text-gray-500">none avoided</span>}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {money && showSources && (
            <p className="text-xs text-gray-600">
              Each discharge is priced by the body system of its principal diagnosis (AHRQ HCUP, 2020 - sources below); a
              group’s cost per readmission is the average over its patients, weighted by their discharge scores. A discharge
              with no usable diagnosis code is priced at the national average {usd(p.readmission_cost_usd)}. Groups where more
              came back than expected count against the total.
            </p>
          )}
        </>
      )}
      {showSources && m.enough && (
        <p className={note}>
          <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
          <span>
            A readmission to another hospital only counts when someone records it, so observed can be too low and these
            savings too high. Expected comes from the model’s discharge scores. Read fewer than about 30 known outcomes as a
            direction, not a result.
            {money && ` Delivery is charged for every discharge counted here, at ${sliders ? `the Delivery cost per patient set below (${usd(dc)})` : usd(dc)}; the projection charges it only for High-band patients.`}
          </span>
        </p>
      )}

      <Projected s={s} what={what} dc={dc} />

      {showSources && (
        <>
          <h3 className="pt-2 text-sm font-semibold text-gray-900">Where these figures come from</h3>
          <ol className="list-decimal space-y-1 pl-5 text-xs text-gray-600">
            {s.sources.map((src) => (
              <li key={src.key}>
                <strong>{src.figure}</strong> - {src.what}. {src.source}{src.year ? `, data from ${src.year}` : ''}.
                {src.url && <> <a href={src.url} target="_blank" rel="noopener noreferrer" className="text-ns-navy underline">source</a></>}
              </li>
            ))}
          </ol>
        </>
      )}
      {showSources && money && p.body_system_costs_usd && (
        <div>
          <h4 className="text-xs font-semibold text-gray-700">Readmission cost by body system (AHRQ HCUP Statistical Brief #304, Figure 2, 2020)</h4>
          <ul className="mt-1 grid gap-x-6 gap-y-0.5 text-xs text-gray-600 sm:grid-cols-2 lg:grid-cols-3">
            {p.body_system_costs_usd.map((b) => (
              <li key={b.key} className="flex justify-between gap-3"><span>{b.label}</span><span className="tabular-nums">{usd(b.cost)}</span></li>
            ))}
          </ul>
        </div>
      )}
    </Section>
  );
}

/**
 * The mood screens patients answered in their weekly check-ins (models/mood_screen.py).
 * Flag only: nothing here changes a risk score, and a screen is not a diagnosis.
 * The comparison is co-occurrence, not cause.
 */
function MentalHealth({ m, days }) {
  const showSources = can(SOURCE_ROLES);
  const compare = m.by_screen.positive.known > 0 || m.by_screen.negative.known > 0;
  return (
    <Section title="Mental health"
      sub={`Mood screens patients answered in their weekly check-ins in the last ${days} days. Screens, not diagnoses: they flag, they never change a risk score.`}
      source={`Mood questions (PHQ-2, PHQ-8) patients answered in their weekly check-ins; Referred counts behavioral health follow-up requests.${m.simulated ? ` ${m.simulated.toLocaleString()} patients’ answers were simulated by the demo setup script.` : ''}`}>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile icon={Brain} label="Patients screened" value={m.screened.toLocaleString()} sub={`answered the PHQ-2 at least once${showSources && m.simulated ? ` · ${m.simulated} with simulated demo answers` : ''}`} />
        <Tile icon={Flag} label="Screened positive" value={m.positive.toLocaleString()} tone={m.positive ? 'amber' : 'gray'}
          sub={`PHQ-2 of 3 or more · ${pct(m.positive, m.screened)} of those screened`} />
        <Tile icon={AlertCircle} label="Moderate or worse" value={m.moderate_or_worse.toLocaleString()}
          tone={m.moderate_or_worse ? 'amber' : 'gray'} sub="PHQ-8 of 10 or more" />
        <Tile icon={CalendarClock} label="Referred" value={m.referred.toLocaleString()}
          sub="behavioural health follow-ups requested" to="/follow-ups" />
      </div>

      {compare && (
        <div className="grid gap-4 sm:grid-cols-2">
          {[['positive', 'Screened positive'], ['negative', 'Screened negative']].map(([k, label]) => {
            const b = m.by_screen[k];
            return (
              <div key={k} className="rounded-lg border border-gray-100 bg-gray-50 p-4">
                <div className="text-sm font-medium text-gray-700">{label}</div>
                <div className="mt-1 text-2xl font-bold text-gray-900">{rate(b.observed_rate)}</div>
                <div className="text-xs text-gray-600">readmitted · {b.known} with a known outcome · expected {rate(b.expected_rate)}</div>
              </div>
            );
          })}
        </div>
      )}

      {showSources && (
        <p className="flex gap-2 rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-700">
          <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
          <span>
            Every discharge with a known 30-day outcome whose patient answered the mood questions, whatever the period above.
            A difference says low mood and readmission went together in these patients, not that one caused the other. Small
            numbers move a lot: read fewer than about 30 known outcomes as a direction, not a result.
            {m.simulated_compared > 0 && ` ${m.simulated_compared} of the discharges compared have simulated demo answers.`}
          </span>
        </p>
      )}
    </Section>
  );
}

function Readmissions({ r }) {
  const showSources = can(SOURCE_ROLES);
  const o = r.overall;
  const ratioText = (x) => (x === null || x === undefined ? '—' : `${x}×`);
  return (
    <Section title="Readmissions: observed against expected"
      sub={showSources
        ? 'Expected is the average discharge score - the model is calibrated, so a band’s scores are its expected rate. Every discharge with a known 30-day outcome, whatever the period above.'
        : 'Every discharge with a known 30-day outcome, whatever the period above.'}
      source={`Outcomes come from the hospital’s own records - a later admission within 30 days, or none by day 30 (${plural(r.sources.records, 'outcome')}) - and from the care team’s record on each patient’s page (${r.sources.care_team}).${r.demo > 0 ? ` ${r.demo.toLocaleString()} are demo outcomes generated by the demo setup script from each patient’s risk score.` : ''} Expected: the model’s discharge risk scores.`}>
      {showSources && r.demo > 0 && (
        <p className="flex gap-2 rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-700">
          <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
          {r.demo_effect !== null && r.demo_effect !== undefined ? (
            <span>
              Demo data: {r.demo.toLocaleString()} of these outcomes were simulated by the demo setup script. They are drawn{' '}
              {Math.round(r.demo_effect * 100)}% below what the patients’ discharge scores expect - a demo scenario at the
              published average effect (Leppin 2014), built into the data, not a result. Who came back follows each
              patient’s own score.
            </span>
          ) : (
            <span>
              Demo data: {r.demo.toLocaleString()} of these outcomes were simulated by the demo script, each drawn from the
              patient’s own discharge risk score - so observed close to expected is by design. They show how this page reads,
              not a result.
            </span>
          )}
        </p>
      )}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile icon={Flag} label="Outcome known" value={o.known.toLocaleString()}
          sub={`of ${r.past_30_days.toLocaleString()} discharges past their 30 days or already back`} />
        <Tile icon={Target} label="Observed" value={rate(o.observed_rate)} sub={`${o.readmitted} readmitted`}
          tone={o.ratio !== null && o.ratio > 1 ? 'red' : o.ratio !== null ? 'green' : 'gray'} />
        <Tile icon={Target} label="Expected" value={rate(o.expected_rate)} sub="from the discharge scores" />
        <Tile icon={Target} label="Observed ÷ expected" value={ratioText(o.ratio)}
          sub={o.ratio === null ? 'no outcomes yet' : o.ratio < 1 ? 'fewer came back than expected' : 'as many or more than expected'} />
      </div>

      <div className="overflow-x-auto rounded-xl border border-gray-200 bg-white shadow-sm">
        <table className="min-w-full text-sm">
          <thead className="bg-gray-50 text-left text-xs font-semibold uppercase tracking-wide text-gray-600">
            <tr>
              <th scope="col" className="px-4 py-3">Band at discharge</th>
              <th scope="col" className="px-4 py-3 text-right">Outcome known</th>
              <th scope="col" className="px-4 py-3 text-right">Readmitted</th>
              <th scope="col" className="px-4 py-3 text-right">Observed</th>
              <th scope="col" className="px-4 py-3 text-right">Expected</th>
              <th scope="col" className="px-4 py-3 text-right">Observed ÷ expected</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {[...r.bands, { band: 'All', ...o }].map((b) => (
              <tr key={b.band} className={b.band === 'All' ? 'font-semibold' : ''}>
                <th scope="row" className="px-4 py-2.5 text-left font-medium text-gray-900">{b.band}</th>
                <td className="px-4 py-2.5 text-right text-gray-800">{b.known.toLocaleString()}</td>
                <td className="px-4 py-2.5 text-right text-gray-800">{b.readmitted.toLocaleString()}</td>
                <td className="px-4 py-2.5 text-right text-gray-800">{rate(b.observed_rate)}</td>
                <td className="px-4 py-2.5 text-right text-gray-800">{rate(b.expected_rate)}</td>
                <td className="px-4 py-2.5 text-right text-gray-800">{ratioText(b.ratio)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {(r.by_checklist.complete.known > 0 || r.by_checklist.incomplete.known > 0) && (
        <div className="grid gap-4 sm:grid-cols-2">
          {[['complete', 'With a complete discharge plan'], ['incomplete', 'With an incomplete plan']].map(([k, label]) => {
            const b = r.by_checklist[k];
            return (
              <div key={k} className="rounded-lg border border-gray-100 bg-gray-50 p-4">
                <div className="text-sm font-medium text-gray-700">{label}</div>
                <div className="mt-1 text-2xl font-bold text-gray-900">{rate(b.observed_rate)}</div>
                <div className="text-xs text-gray-600">readmitted · {b.known} with a known outcome · expected {rate(b.expected_rate)}</div>
              </div>
            );
          })}
        </div>
      )}

      {showSources && (
        <p className="flex gap-2 rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-700">
          <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
          <span>
            Outcomes come from the hospital’s own records ({r.sources.records}) and from the care team ({r.sources.care_team}){r.demo > 0 && `, and ${r.demo.toLocaleString()} simulated by the demo script`},
            recorded on each patient’s page. A readmission to another hospital only counts when someone records it, so the
            observed rate can be too low but not too high. Small numbers move a lot: read a band with fewer than about 30 known
            outcomes as a direction, not a result.
          </span>
        </p>
      )}
    </Section>
  );
}

/** One group in a "who was readmitted" card: its rate and bar, or why it is not shown. */
function GroupRow({ label, cell }) {
  if (cell.hidden) {
    return (
      <li className="flex justify-between gap-3 text-sm">
        <span className="text-gray-700">{label}</span>
        <span className="text-right text-xs text-gray-500">{HIDDEN[cell.hidden]}</span>
      </li>
    );
  }
  return (
    <li>
      <div className="flex justify-between text-sm"><span className="text-gray-700">{label}</span>
        <span className="font-semibold text-gray-900">{rate(cell.observed_rate)} <span className="font-normal text-gray-500">· {cell.readmitted.toLocaleString()} of {cell.known.toLocaleString()}</span></span></div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-gray-100"><div className="h-full rounded-full bg-ns-navy/70" style={{ width: `${Math.min(100, Math.round(cell.observed_rate || 0))}%` }} /></div>
    </li>
  );
}

const WHO_SOURCE = 'Age, sex, insurance, earlier admissions and where the patient went come from the hospital’s records (ingested admissions), the patient list, or the inputs the model was given.';

/**
 * Who came back (api/outcomes.py readmission_detail): readmitted patients against
 * those who were not, by who they were, their conditions and their last readings.
 * Descriptive - a difference says two things went together, never that one caused
 * the other. The server withholds every group of fewer than 11 patients; this page
 * only says so.
 */
function ReadmissionDetail({ d }) {
  const showSources = can(SOURCE_ROLES);
  if (!d.enough) {
    return (
      <Section title="Who comes back" sub="Readmitted patients against those who were not: who they were, their conditions and their last readings."
        source={`The known outcomes counted under Readmissions above. ${WHO_SOURCE}`}>
        <p className="flex gap-2 rounded-lg border border-gray-200 bg-gray-50 p-4 text-sm text-gray-700">
          <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
          <span>
            Not enough known outcomes yet: {d.known.toLocaleString()} of the {d.min_group} needed. These comparisons appear once
            at least {d.min_group} discharges have a known 30-day outcome - from the hospital’s records or recorded on each
            patient’s page.
          </span>
        </p>
      </Section>
    );
  }
  const mix = d.conditions;
  const lr = d.last_readings;
  const side = (word, s) => `${word}: ${shown(s.with_readings)} of ${shown(s.known)} had a reading ${word === 'Readmitted' ? 'before they came back' : 'in their 30 days'} (${shown(s.no_readings)} had none).`;
  // The server sends no counts at all when any group in them is fewer than 11.
  const withheld = lr.readmitted.known === null;
  const share = (x) => (x.reported === 0 ? <span className="text-xs text-gray-500">not reported</span>
    : <>{rate(x.share)} <span className="text-xs text-gray-500">· {x.with.toLocaleString()} of {x.reported.toLocaleString()}</span></>);
  return (
    <>
      {showSources && d.demo > 0 && (
        <p className="flex gap-2 rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-700">
          <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
          <span>
            {d.demo.toLocaleString()} of these outcomes are simulated demo data, and so are their weekly readings. Both come
            from the same risk scores, so differences between readmitted and not readmitted are built into the data, not
            found in it.
          </span>
        </p>
      )}
      <Section title="Who was readmitted"
        source={`The known outcomes counted under Readmissions above${d.demo > 0 ? `, ${d.demo.toLocaleString()} of them demo outcomes generated by the demo setup script from each patient’s risk score` : ''}. ${WHO_SOURCE}`}
        sub={`Readmission rate by group, against ${rate(d.overall.observed_rate)} for all ${d.overall.known.toLocaleString()} discharges with a known 30-day outcome, whatever the period above.`}>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {d.who.map((dim) => (
            <section key={dim.key} className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
              <h3 className="text-sm font-semibold text-gray-900">{dim.label}</h3>
              <p className="text-xs text-gray-500">Readmitted · of the group with a known outcome</p>
              <ul className="mt-3 space-y-2.5">
                {dim.groups.filter((g) => g.hidden || g.known).map((g) => <GroupRow key={g.key} label={g.label} cell={g} />)}
              </ul>
            </section>
          ))}
        </div>
        {showSources && (
          <p className="flex gap-2 rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-700">
            <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
            <span>
              “Not recorded” is a group of its own, never dropped: insurance and where the patient went come from the hospital’s
              records or the model’s stored inputs. A group of fewer than 11 patients is never shown; when one is hidden, the next
              smallest is hidden too, so it cannot be worked out from the total. A difference says these things went together,
              not that one caused the other.
            </span>
          </p>
        )}
      </Section>

      <Section title="Disease mix" sub="Readmission rate with and without each condition. A patient with several conditions counts under each."
        source="Diagnoses on the hospital’s records (ingested admissions), otherwise the conditions on the patient list, sorted into Preventra’s monitoring groups.">
        {mix.known === null ? (
          <p className="flex gap-2 rounded-lg border border-gray-200 bg-gray-50 p-4 text-sm text-gray-700">
            <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
            <span>Hidden: fewer than 11 discharges have, or lack, diagnoses on record, so any comparison could be used to pick them out.</span>
          </p>
        ) : mix.conditions.length ? (
          <div className="overflow-x-auto rounded-xl border border-gray-200 bg-white shadow-sm">
            <table className="min-w-full text-sm">
              <thead className="bg-gray-50 text-left text-xs font-semibold uppercase tracking-wide text-gray-600">
                <tr>
                  <th scope="col" className="px-4 py-3">Condition</th>
                  <th scope="col" className="px-4 py-3 text-right">With it</th>
                  <th scope="col" className="px-4 py-3 text-right">Without it</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {mix.conditions.map((c) => (
                  <tr key={c.key}>
                    <th scope="row" className="px-4 py-2.5 text-left font-medium text-gray-900">{c.label}</th>
                    {c.hidden ? (
                      <td colSpan={2} className="px-4 py-2.5 text-right text-xs text-gray-500">
                        {c.hidden === 'complement' ? 'Hidden with a smaller group so neither can be worked out' : 'Fewer than 11 patients with or without it - hidden'}
                      </td>
                    ) : [c.with, c.without].map((x, i) => (
                      <td key={i} className="px-4 py-2.5 text-right text-gray-800">
                        {rate(x.observed_rate)} <span className="text-xs text-gray-500">· {x.readmitted.toLocaleString()} of {x.known.toLocaleString()}</span>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="text-sm text-gray-600">No condition matched these patients’ diagnoses.</p>}
        {mix.known !== null && mix.unknown !== 0 && (
          <p className="text-sm text-gray-600">{shown(mix.unknown)} discharges with no diagnoses on record are left out.</p>
        )}
      </Section>

      <Section title="Readings before readmission"
        source={`Each patient’s last weekly reading held in Preventra before the day they came back or day 30 - from the hospital’s feed for ingested admissions, otherwise Preventra’s weekly monitoring.${withheld ? '' : lr.simulated === null ? ' Some are simulated.' : lr.simulated ? ` ${lr.simulated.toLocaleString()} of these readings are simulated.` : ''}`}
        sub="Each warning sign at the patient’s last weekly reading: before the day they came back, or within their 30 days for those who did not.">
        {!withheld && (
          <p className="text-sm text-gray-700">
            {side('Readmitted', lr.readmitted)} {side('Not readmitted', lr.not_readmitted)}
          </p>
        )}
        {withheld ? (
          <p className="flex gap-2 rounded-lg border border-gray-200 bg-gray-50 p-4 text-sm text-gray-700">
            <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
            <span>Hidden: fewer than 11 patients are in one of the groups (with or without a reading, or readmitted with no date), so showing the rest could be used to pick them out.</span>
          </p>
        ) : lr.hidden ? (
          <p className="flex gap-2 rounded-lg border border-gray-200 bg-gray-50 p-4 text-sm text-gray-700">
            <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
            <span>Not enough patients with readings to compare yet: at least {d.min_group} are needed in each group.</span>
          </p>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-gray-200 bg-white shadow-sm">
            <table className="min-w-full text-sm">
              <thead className="bg-gray-50 text-left text-xs font-semibold uppercase tracking-wide text-gray-600">
                <tr>
                  <th scope="col" className="px-4 py-3">Warning sign</th>
                  <th scope="col" className="px-4 py-3 text-right">Readmitted</th>
                  <th scope="col" className="px-4 py-3 text-right">Not readmitted</th>
                  <th scope="col" className="px-4 py-3 text-right">Readmitted ÷ not</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {lr.signs.map((x) => (
                  <tr key={x.key}>
                    <th scope="row" className="px-4 py-2.5 text-left font-medium text-gray-900">
                      {x.label}
                      <div className="text-xs font-normal text-gray-500">{x.detail}</div>
                    </th>
                    {x.hidden ? (
                      <td colSpan={3} className="px-4 py-2.5 text-right text-xs text-gray-500">A group of fewer than 11 - hidden</td>
                    ) : (
                      <>
                        <td className="px-4 py-2.5 text-right text-gray-800">{share(x.readmitted)}</td>
                        <td className="px-4 py-2.5 text-right text-gray-800">{share(x.not_readmitted)}</td>
                        <td className="px-4 py-2.5 text-right text-gray-800">
                          {x.ratio !== null ? `${x.ratio}×` : x.readmitted.share > 0 && x.not_readmitted.share === 0 ? 'only in readmitted' : '—'}
                        </td>
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!withheld && lr.undated !== 0 && (
          <p className="text-sm text-gray-600">{shown(lr.undated)} readmissions with no date are left out: their readings cannot be split into before and after.</p>
        )}
        {showSources && !withheld && lr.simulated !== 0 && (
          <p className="text-sm text-gray-600">
            {lr.simulated === null ? 'Some' : lr.simulated.toLocaleString()} of these last readings are simulated demo data, not readings from patients.
          </p>
        )}
        {showSources && !withheld && !lr.hidden && (
          <p className="flex gap-2 rounded-lg border border-gray-200 bg-white p-4 text-sm text-gray-700">
            <Info size={16} className="mt-0.5 shrink-0 text-gray-500" />
            <span>
              Sorted by how much more common each sign was among readmitted patients. Each share is of the patients whose last
              reading reported that sign - a blank is not counted as a no. A sign that was more common before readmission went
              together with coming back in these patients; it does not show that it caused it. Small numbers move a lot: read
              fewer than about 30 in a group as a direction, not a result.
            </span>
          </p>
        )}
      </Section>
    </>
  );
}
