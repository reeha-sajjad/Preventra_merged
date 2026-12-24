import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Target, AlertCircle, BellRing, Timer, CalendarClock, PhoneOff, ClipboardCheck, HeartHandshake, Users,
  MessageSquareText, Flag, Info, Brain, ShieldCheck, Wallet, ChevronDown, ArrowRight,
} from 'lucide-react';
import { getOutcomes } from '../api';
import SourceNote from '../components/shared/SourceNote';
import { can, SOURCE_ROLES } from '../roles';

/**
 * Outcomes (api/outcomes.py): did the care team act on what Preventra told
 * them, and did fewer patients come back? Acting on it - alerts, follow-ups,
 * staying in touch, discharge plans - over a chosen period (follow-ups
 * overdue now is the Follow-ups page's Overdue box, whatever the period); readmissions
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
const rate = (r) => (r === null || r === undefined ? '—' : `${Math.round(r)}%`);   // whole numbers on this page
const whole = (r) => (r === null || r === undefined ? '—' : `${Math.round(r)}%`);   // headline rates, no decimals
const plural = (n, word) => `${(n ?? 0).toLocaleString()} ${word}${n === 1 ? '' : 's'}`;
const shown = (n) => (n === null || n === undefined ? 'fewer than 11' : n.toLocaleString());
// "N of them were simulated by the demo setup script", for a source note.
const sim = (n, what) => (n ? ` ${n.toLocaleString()} ${what} simulated by the demo setup script and labeled “Demo data (simulated)”.` : '');
const usd = (v) => (v === null || v === undefined ? '—' : `${v < 0 ? '−' : ''}$${Math.abs(Math.round(v)).toLocaleString('en-US')}`);
const usdShort = (v) => new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 2 }).format(v);
// Short money for headline figures: whole thousands, or millions to one decimal.
const usdCompact = (v) => {
  const a = Math.abs(v); const sign = v < 0 ? '−' : '';
  return a >= 1e6 ? `${sign}$${(a / 1e6).toFixed(1)}M` : a >= 1e3 ? `${sign}$${Math.round(a / 1e3)}K` : `${sign}$${Math.round(a)}`;
};
const sharePct = (x) => `${(100 * x).toFixed(1)}%`;
const oneDecimal = (v) => `${v < 0 ? '−' : ''}${Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`;
const HIDDEN = {
  small: 'Fewer than 11 patients - hidden',
  complement: 'Hidden so the smaller group beside it cannot be worked out',
};

// Summary tiles: the shared KpiTile, drawn as GLP-1's KPICard.
function Section({ title, sub, source, children, collapsible = false, defaultOpen = true, hideHeading = false }) {
  const showSources = can(SOURCE_ROLES);
  // No heading: the children are cards of their own (the Readmissions tab's headline and table).
  if (hideHeading) return <div className="flex flex-col gap-4">{children}</div>;
  const heading = (
    <div className="min-w-0">
      <div className="flex items-center gap-2.5">
        {collapsible && <span aria-hidden="true" className="text-[13px] text-[#5a6b78] transition-transform group-open:rotate-90">▸</span>}
        <h2 className="m-0 font-display text-[16px] font-semibold text-[#0e1b2a]">{title}</h2>
        {source && showSources && <SourceNote label={`Where the “${title}” numbers come from`}>{source}</SourceNote>}
      </div>
      {sub && <p className={`m-0 mt-1 text-[13px] text-[#5a6b78] ${collapsible ? 'pl-[22px]' : ''}`}>{sub}</p>}
    </div>
  );
  // A secondary breakdown folds away: a <details> keeps it keyboard- and screen-reader-friendly.
  if (collapsible) {
    return (
      <details className={`group ${CARD}`} open={defaultOpen}>
        <summary className="cursor-pointer list-none px-6 py-[18px] [&::-webkit-details-marker]:hidden">{heading}</summary>
        <div className="flex flex-col gap-4 border-t border-[#f0f4f8] px-6 pb-6 pt-5">{children}</div>
      </details>
    );
  }
  return (
    <section className={`${CARD} px-6 py-5`}>
      {heading}
      <div className="mt-4 flex flex-col gap-4">{children}</div>
    </section>
  );
}

// A figure inside a section card: flat, so cards never sit inside cards.
function Tile({ label, value, sub, tone = 'gray', to }) {
  const ink = tone === 'red' ? '#c62828' : tone === 'amber' ? '#b45309' : '#0e1b2a';
  const body = (
    <>
      <div className="text-[12px] font-semibold uppercase leading-snug tracking-[.06em] text-[#5a6b78]">{label}</div>
      <div className="mt-2 font-display text-[24px] font-semibold leading-none" style={{ color: ink }}>{value}</div>
      {sub && <div className="mt-2 text-[12px] leading-snug text-[#5a6b78]">{sub}</div>}
    </>
  );
  const cls = 'block rounded-[10px] bg-[#f7fafb] px-4 py-4';
  return to ? <Link to={to} className={`${cls} no-underline hover:bg-[#eef3f5]`}>{body}</Link> : <div className={cls}>{body}</div>;
}

// A short note under a figure or table.
const NOTE = 'flex gap-2 rounded-[10px] bg-[#f7fafb] px-4 py-3 text-[13px] leading-relaxed text-[#5a6b78]';

// The tabs across the top: one subject at a time instead of one long page.
function TabBar({ tabs, active, onChange }) {
  return (
    <div role="tablist" aria-label="Outcomes sections" className="flex flex-wrap gap-7">
      {tabs.map(([key, label]) => (
        <button key={key} type="button" role="tab" aria-selected={active === key} onClick={() => onChange(key)}
          className={`border-0 bg-transparent px-0 py-3.5 text-[14px] transition-colors ${
            active === key ? 'font-semibold text-[#0e1b2a] shadow-[inset_0_-3px_0_#3ecfae]' : 'text-[#5a6b78] hover:text-[#0e1b2a]'}`}>
          {label}
        </button>
      ))}
    </div>
  );
}

/**
 * The range of readmissions chance alone would give, if the discharge scores are right: the
 * predicted count plus or minus about two standard deviations (a normal approximation to the
 * binomial). Outside it, the difference is unlikely to be luck. Null with no known outcomes.
 */
function normalRange(o) {
  if (!o.known || o.expected_rate === null || o.expected_rate === undefined) return null;
  const p = o.expected_rate / 100;
  const predicted = p * o.known;
  const sd = Math.sqrt(o.known * p * (1 - p));
  return { predicted: Math.round(predicted), low: Math.max(0, Math.floor(predicted - 1.96 * sd)), high: Math.ceil(predicted + 1.96 * sd) };
}

// A plain, neutral verdict on actual against predicted: never "good" or "bad", only what the numbers support.
function verdict(o, range) {
  if (!range) return null;
  if (o.known < 30) return { text: 'Too few patients to compare', cls: 'bg-[#edf2f4] text-[#1d3046]' };
  if (o.readmitted < range.low) return { text: 'Lower than predicted', cls: 'bg-[#edf2f4] text-[#1d3046]' };
  if (o.readmitted > range.high) return { text: 'Higher than predicted', cls: 'bg-amber-50 text-amber-800' };
  return { text: 'Close to predicted', cls: 'bg-[#edf2f4] text-[#1d3046]' };
}

function Bar({ label, count, total, tone = 'bg-[#1b4f8a]' }) {
  const width = total ? Math.round((100 * count) / total) : 0;
  return (
    <li>
      <div className="flex justify-between text-sm"><span className="text-[#1d3046]">{label}</span>
        <span className="font-semibold text-[#0e1b2a]">{count.toLocaleString()} <span className="font-normal text-[#5a6b78]">· {pct(count, total)}</span></span></div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[#edf2f4]"><div className={`h-full rounded-full ${tone}`} style={{ width: `${width}%` }} /></div>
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
  const [tab, setTab] = useState('summary');
  const [annual, setAnnual] = useState(null);
  const [effectPct, setEffectPct] = useState(null);
  const [deliveryCost, setDeliveryCost] = useState(null);
  const what = { annual, setAnnual, effectPct, setEffectPct, deliveryCost, setDeliveryCost };

  useEffect(() => {
    let live = true;
    getOutcomes(days).then((d) => { if (live) setData(d); }).catch((e) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [days]);

  const tabs = [
    ['summary', 'Summary'],
    ['care', 'Alerts & follow-ups'],
    ['readmissions', 'Readmissions'],
    ...(!data || data.savings ? [['savings', 'Savings']] : []),
  ];
  const current = tabs.some(([k]) => k === tab) ? tab : 'summary';

  return (
    <div className="flex min-h-full flex-col text-[#0e1b2a]">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-[#dfe7e9] bg-white px-4 sm:px-8">
        <TabBar tabs={tabs} active={current} onChange={setTab} />
        <div role="group" aria-label="Period" className="my-2 inline-flex rounded-lg bg-[#edf2f4] p-[3px]">
          {(data?.periods || [7, 30, 90]).map((d) => (
            <button key={d} type="button" aria-pressed={days === d}
              onClick={() => { if (d !== days) { setData(null); setError(null); setDays(d); } }}
              className={`rounded-md border-0 px-3 py-1.5 text-[13px] ${days === d ? 'bg-white font-semibold text-[#0e1b2a] shadow-[0_1px_3px_rgba(14,27,42,.08)]' : 'bg-transparent text-[#5a6b78] hover:text-[#0e1b2a]'}`}>
              {d} days
            </button>
          ))}
        </div>
      </div>

      <div className="flex flex-col gap-4 px-4 py-6 sm:px-8">
        {error && (
          <div className="flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-red-800">
            <AlertCircle size={20} className="mt-0.5 shrink-0" />
            <div><div className="font-semibold">The outcomes couldn’t load</div><div className="mt-0.5 text-sm">{error}</div></div>
          </div>
        )}
        {!data && !error && (
          <div className="flex animate-pulse flex-col gap-4">
            <div className="h-56 rounded-xl bg-[#e8eef0]" />
            <div className="h-28 rounded-xl bg-[#e8eef0]" />
            <div className="h-64 rounded-xl bg-[#e8eef0]" />
          </div>
        )}
        {data && <Body data={data} what={what} tab={current} setTab={setTab} />}
      </div>
    </div>
  );
}

function Body({ data, what, tab, setTab }) {
  const r = data.readmissions;
  return (
    <>
      {tab === 'summary' && <Summary data={data} onOpen={setTab} what={what} />}
      {tab === 'care' && <CareTab data={data} />}
      {tab === 'readmissions' && (
        <>
          <Readmissions r={r} />
          {data.readmission_detail && <ReadmissionDetail d={data.readmission_detail} />}
        </>
      )}
      {tab === 'savings' && data.savings && <Savings s={data.savings} what={what} />}
    </>
  );
}

// The hospital's agreed 30-day readmission target, in percent (e.g. 12). Null until the hospital
// sets one: the Summary then shows the rate and the predicted rate, and no target line.
const READMISSION_TARGET_PCT = null;

// Wireframe colours (the shared Preventra tokens).
const INK = '#0e1b2a';
const MUTED = '#5a6b78';
const CARD = 'rounded-xl border border-[#dfe7e9] bg-white shadow-[0_1px_3px_rgba(14,27,42,.06)]';

/**
 * The projection's headline at its defaults (or what was typed on the Savings tab): the same
 * sums Projected() does, so the Summary and the Savings tab always show the same figure.
 */
function projectedTotals(s, what) {
  const p = s?.projected;
  if (!p || !p.by_group || !p.annual_range || !p.effect_range) return null;
  const money = s.costs_shown;
  const n = Math.min(p.annual_range.input_max, Math.max(0, Math.floor(Number(what.annual ?? String(p.default_annual_discharges)) || 0)));
  const effect = (what.effectPct ?? Math.round(p.effect_range.default * 100)) / 100;
  const dc = money ? (what.deliveryCost ?? p.delivery_cost_usd) : null;
  let avoided = 0;
  let gross = 0;
  for (const g of p.by_group) {
    const a = n * p.readmission_rate * g.high_share_of_readmissions * effect;
    avoided += a;
    if (money) gross += a * g.cost_usd;
  }
  return { avoided, net: money ? gross - n * p.high_share_of_discharges * dc : null, money };
}

/**
 * Readmission rate over the latest month of finished outcomes (api/outcomes._trend): running
 * totals, week by week, so the last point is the whole month - actual against predicted.
 */
function TrendChart({ trend }) {
  const [open, setOpen] = useState(true);
  const pts = trend?.weekly || [];
  const withData = pts.filter((p) => p.known > 0);
  const title = 'Readmission rate';
  const fmt = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  const span = trend?.since && trend?.until ? `${fmt(trend.since)} – ${fmt(trend.until)}` : null;
  if (withData.length < 2) {
    return (
      <section className={`${CARD} px-6 py-5`}>
        <h2 className="m-0 font-display text-[16px] font-semibold" style={{ color: INK }}>{title}</h2>
        <p className="m-0 mt-2 text-[13px]" style={{ color: MUTED }}>Not enough finished outcomes in the past month to draw a trend.</p>
      </section>
    );
  }
  const vals = withData.flatMap((p) => [p.observed_rate, p.expected_rate]).concat(READMISSION_TARGET_PCT ?? []);
  const step = Math.max(...vals) - Math.min(...vals) > 40 ? 20 : 10;
  const lo = Math.max(0, Math.floor((Math.min(...vals) - 3) / step) * step);
  const hi = Math.max(lo + step, Math.ceil((Math.max(...vals) + 3) / step) * step);
  const W = 860; const L = 48; const R = 820; const T = 14; const B = 180;
  const n = pts.length;
  const x = (i) => L + ((R - L) * i) / Math.max(1, n - 1);
  const y = (v) => B - ((v - lo) / (hi - lo)) * (B - T);
  const line = (key) => pts.map((p, i) => (p.known > 0 && p[key] !== null ? `${x(i)},${y(p[key])}` : null)).filter(Boolean).join(' ');
  const ticks = [];
  for (let t = lo; t <= hi; t += step) ticks.push(t);
  const last = pts[pts.length - 1];
  return (
    <section className={`${CARD} px-6 py-5`}>
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="flex w-full cursor-pointer items-center gap-2.5 border-0 bg-transparent p-0 text-left">
        <span className="text-[13px]" style={{ color: MUTED }}>{open ? '▾' : '▸'}</span>
        <h2 className="m-0 font-display text-[16px] font-semibold" style={{ color: INK }}>{title}</h2>
        {span && <span className="text-[13px]" style={{ color: MUTED }}>{span}</span>}
        <span className="ml-auto text-[13px] font-medium text-[#21836d]">{open ? 'Hide' : 'Show'}</span>
      </button>
      <p className="m-0 mt-1 pl-[22px] text-[13px]" style={{ color: MUTED }}>
        Running readmission rate for patients whose 30 days after discharge ended in this period.
      </p>
      {open && (
        <div className="mt-4">
          <div className="flex flex-wrap items-center gap-5 pl-[22px] text-[12px]" style={{ color: MUTED }}>
            <span className="flex items-center gap-1.5"><span className="inline-block h-[3px] w-4 rounded bg-[#1b4f8a]" />Actual</span>
            <span className="flex items-center gap-1.5"><span className="inline-block w-4 border-t-[3px] border-dashed border-[#a6b6bf]" />Predicted</span>
            {READMISSION_TARGET_PCT !== null && (
              <span className="flex items-center gap-1.5"><span className="inline-block w-4 border-t-2 border-dotted border-[#3ecfae]" />Target ({READMISSION_TARGET_PCT}%)</span>
            )}
          </div>
          <svg role="img" aria-label={`${title}: actual ${whole(last.observed_rate)} against ${whole(last.expected_rate)} predicted`} viewBox={`0 0 ${W} 204`} className="mt-2 block h-auto w-full">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={L} y1={y(t)} x2={R + 24} y2={y(t)} stroke="#e6edf0" />
                <text x={L - 12} y={y(t) + 4} fontSize="12" fill={MUTED} textAnchor="end">{t}%</text>
              </g>
            ))}
            {READMISSION_TARGET_PCT !== null && (
              <line x1={L} y1={y(READMISSION_TARGET_PCT)} x2={R + 24} y2={y(READMISSION_TARGET_PCT)} stroke="#3ecfae" strokeWidth="2" strokeDasharray="2 5" />
            )}
            <polyline fill="none" stroke="#a6b6bf" strokeWidth="2.5" strokeDasharray="6 6" points={line('expected_rate')} />
            <polyline fill="none" stroke="#1b4f8a" strokeWidth="3" strokeLinejoin="round" points={line('observed_rate')} />
            {pts.map((p, i) => (
              <g key={p.until}>
                {p.known > 0 && (
                  <circle cx={x(i)} cy={y(p.observed_rate)} r="4.5" fill="#fff" stroke="#1b4f8a" strokeWidth="2.5">
                    <title>{`To ${fmt(p.until)}: ${whole(p.observed_rate)} readmitted, ${whole(p.expected_rate)} predicted`}</title>
                  </circle>
                )}
                <text x={x(i)} y={B + 22} fontSize="12" fill={MUTED} textAnchor="middle">{fmt(p.until)}</text>
              </g>
            ))}
            {last.known > 0 && (
              <>
                <text x={R + 10} y={y(last.observed_rate) + 4} fontSize="12" fontWeight="600" fill="#1b4f8a">{whole(last.observed_rate)}</text>
                <text x={R + 10} y={y(last.expected_rate) + 4} fontSize="12" fill={MUTED}>{whole(last.expected_rate)}</text>
              </>
            )}
          </svg>
          <p className="m-0 mt-2 pl-[22px] text-[12px]" style={{ color: MUTED }}>
            Actual: readmitted within 30 days. Predicted: the risk model’s forecast at discharge.
          </p>
        </div>
      )}
    </section>
  );
}

/**
 * The first thing anyone sees: the main result and the findings behind it, then what needs
 * someone today, the trend, and the alerts in one line. Every figure is the same one the other
 * tabs show; nothing is new or rounded up.
 */
function Summary({ data, onOpen, what }) {
  const { alerts: a, followups: f, contact: c, discharge_planning: p, readmissions: r } = data;
  const o = r.overall;
  const range = normalRange(o);
  const v = verdict(o, range);
  const money = projectedTotals(data.savings, what);
  // Readmissions against the model's prediction, as a relative change of the unrounded rates:
  // 23% actual against 28.1% predicted is 18% fewer readmissions (5 percentage points lower).
  const rel = o.known && o.expected_rate ? Math.round((1 - o.observed_rate / o.expected_rate) * 100) : null;
  const diffText = rel === null ? null
    : rel > 0 ? `${rel}% fewer readmissions than predicted`
      : rel < 0 ? `${-rel}% more readmissions than predicted` : 'Same as predicted';
  const target = READMISSION_TARGET_PCT;
  const vsTarget = target === null || o.observed_rate === null || o.observed_rate === undefined ? null
    : o.observed_rate < target
      ? (target - o.observed_rate <= 0.5 ? 'Just under target' : 'Under target')
      : o.observed_rate === target ? 'At target' : 'Above target';

  const neutral = { bg: '#edf2f7', ink: '#1d3046' };
  const findings = [
    o.known > 0 && {
      key: 'back', n: whole(o.observed_rate), t: 'of discharged patients readmitted within 30 days',
      s: `${whole(o.expected_rate)} predicted readmissions`,
      tag: diffText ? { text: rel > 0 ? `${rel}% fewer than predicted` : rel < 0 ? `${-rel}% more than predicted` : diffText, ...(rel > 0 ? { bg: '#e6f4ea', ink: '#2e7d32' } : rel < 0 ? { bg: '#fff3e0', ink: '#92400e' } : neutral) } : null,
      open: 'readmissions',
    },
    a.raised > 0 && {
      key: 'seen', n: pct(a.acknowledged, a.raised), t: 'of clinical alerts acknowledged',
      s: `${a.acknowledged.toLocaleString()} of ${a.raised.toLocaleString()}${a.median_hours_to_acknowledge === null || a.median_hours_to_acknowledge === undefined ? '' : ` · median ${hours(a.median_hours_to_acknowledge)} to acknowledge`}`,
      open: 'care',
    },
    money && (money.money
      ? { key: 'save', n: usdCompact(money.net), t: money.net >= 0 ? 'projected annual net savings' : 'projected annual net cost',
        s: 'Net of programme costs', tag: { text: 'Projection', ...neutral }, open: 'savings' }
      : { key: 'save', n: oneDecimal(money.avoided), t: 'projected readmissions avoided a year', s: null, tag: { text: 'Projection', ...neutral }, open: 'savings' }),
  ].filter(Boolean);

  const noPlan = Math.max(0, p.discharges - p.complete);
  const todo = [
    f.overdue > 0 && { key: 'fu', n: f.overdue, text: 'open more than 7 days', to: '/follow-ups', bg: '#fff3e0', ink: '#b45309', kind: 'Follow-up tasks' },
    c.overdue_now > 0 && { key: 'rd', n: c.overdue_now, text: `patient${c.overdue_now === 1 ? '' : 's'} with no readings since a warning sign`, to: '/patients?trend=NeedsAttention', bg: '#ffebee', ink: '#c62828', kind: 'Patient monitoring' },
    noPlan > 0 && { key: 'dp', n: noPlan, text: `discharge${noPlan === 1 ? '' : 's'} without a completed discharge plan`, to: '/patients', bg: '#ebf4ff', ink: '#1b4f8a', kind: 'Discharge planning' },
  ].filter(Boolean);

  return (
    <div className="flex flex-col gap-4" style={{ color: INK }}>
      <section aria-label="Key findings" className={`${CARD} grid overflow-hidden lg:grid-cols-[340px_1fr]`}>
        <div className="flex flex-col justify-center gap-2 p-7" style={{ background: '#1b4f8a', color: '#fff' }}>
          <span className="text-[12px] font-semibold uppercase tracking-[.06em] text-white/70">{target === null ? '30-day readmission rate' : 'Our target'}</span>
          <span className="text-[15px] text-white/85">
            {target === null ? (o.known ? `Risk model predicted ${whole(o.expected_rate)}` : 'No outcomes recorded yet') : `Keep 30-day readmissions under ${target}%`}
          </span>
          <div className="mt-1.5 flex items-baseline gap-2.5">
            <span className="font-display text-[44px] font-semibold leading-none">{whole(o.observed_rate)}</span>
          </div>
          {(vsTarget || diffText) && (
            <span className="mt-1 self-start rounded-full bg-white/15 px-2.5 py-1 text-[13px] font-semibold text-white">{vsTarget || diffText}</span>
          )}
        </div>
        <div className="flex flex-col px-6 py-5">
          <h2 className="m-0 mb-1 font-display text-[16px] font-semibold">Key findings</h2>
          {findings.length ? findings.map((x) => (
            <button key={x.key} type="button" onClick={() => onOpen(x.open)}
              className="grid w-full cursor-pointer grid-cols-[minmax(96px,auto)_1fr_auto] items-center gap-5 border-0 border-t border-solid border-[#f0f4f8] bg-transparent py-3 text-left hover:bg-[#f8fafb]">
              <span className="whitespace-nowrap font-display text-[26px] font-semibold">{x.n}</span>
              <span className="flex flex-col gap-0.5">
                <span className="text-[14px] font-medium">{x.t}</span>
                {x.s && <span className="text-[13px]" style={{ color: MUTED }}>{x.s}</span>}
              </span>
              {x.tag
                ? <span className="whitespace-nowrap rounded-full px-2.5 py-[3px] text-[12px] font-semibold" style={{ background: x.tag.bg, color: x.tag.ink }}>{x.tag.text}</span>
                : <ArrowRight size={16} style={{ color: MUTED }} aria-hidden="true" />}
            </button>
          )) : <p className="mt-2 text-[13px]" style={{ color: MUTED }}>No data for this period.</p>}
        </div>
      </section>

      <section className={`${CARD} px-5 py-[18px]`}>
        <h2 className="m-0 font-display text-[16px] font-semibold">Requires attention</h2>
        {todo.length ? (
          <div className="mt-3 grid gap-3 sm:grid-cols-[repeat(auto-fit,minmax(240px,1fr))]">
            {todo.map((t) => (
              <Link key={t.key} to={t.to} className="flex items-center gap-3 rounded-[10px] p-3 no-underline hover:opacity-90" style={{ background: t.bg, color: INK }}>
                <span className="min-w-8 font-display text-[22px] font-semibold" style={{ color: t.ink }}>{t.n.toLocaleString()}</span>
                <span className="flex flex-col gap-0.5">
                  <span className="text-[11px] font-semibold uppercase tracking-[.06em]" style={{ color: t.ink }}>{t.kind}</span>
                  <span className="text-[13px] leading-snug">{t.text}</span>
                </span>
              </Link>
            ))}
          </div>
        ) : <p className="mt-2 text-[13px]" style={{ color: MUTED }}>No items require attention.</p>}
      </section>

      <TrendChart trend={r.trend} />

    </div>
  );
}

// ---------------------------------------------------------------- Alerts & follow-ups
// Targets for the care-team figures. PLACEHOLDERS until the hospital sets its own (the page says
// so): `min` is a floor (higher is better), `max` a ceiling (lower is better).
const CARE_TARGETS = {
  planComplete: { min: 90 },        // % of discharges with a completed discharge plan
  followupBooked: { min: 90 },      // % of discharges with a follow-up booked on the plan
  needsScreened: { min: 90 },       // % of discharges screened for social needs
  acknowledged: { min: 90 },        // % of alerts acknowledged
  hoursToAck: { max: 4 },           // median hours from alert to acknowledgement
  reviewed: { min: 75 },            // % of alerts reviewed by a clinician
  overdueFollowups: { max: 0 },     // follow-ups open more than 7 days
};
const pctNum = (n, d) => (d ? Math.round((100 * n) / d) : null);

// On target / Below target against a CARE_TARGETS entry, or null when there is nothing to judge.
function judge(value, t) {
  if (value === null || value === undefined || !t) return null;
  const ok = t.min !== undefined ? value >= t.min : value <= t.max;
  return ok ? { text: 'On target', bg: '#e6f4ea', ink: '#2e7d32' } : { text: 'Off target', bg: '#fff3e0', ink: '#92400e' };
}

// A key figure: label (with an optional hover note), value, one caption, and its target.
function Kpi({ label, note, value, sub, target, status, tone = 'gray', to, meter }) {
  const ink = tone === 'red' ? '#c62828' : tone === 'amber' ? '#b45309' : '#0e1b2a';
  const body = (
    <>
      <div className="text-[12px] font-semibold uppercase leading-snug tracking-[.06em] text-[#5a6b78]" title={note}>
        {label}{note && <span aria-hidden="true" className="ml-1 cursor-help normal-case text-[#8a9aa6]">ⓘ</span>}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1">
        <span className="font-display text-[24px] font-semibold leading-none" style={{ color: ink }}>{value}</span>
        {status && <span className="whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold" style={{ background: status.bg, color: status.ink }}>{status.text}</span>}
      </div>
      {meter && meter.value !== null && meter.value !== undefined && (
        <div className="relative mt-3 h-1.5 rounded-full bg-[#e3eaed]" aria-hidden="true">
          <div className="h-full rounded-full" style={{ width: `${Math.min(100, meter.value)}%`, background: status && status.text === 'On target' ? '#2e7d32' : '#1b4f8a' }} />
          {meter.target !== undefined && <div className="absolute -top-[3px] h-3 w-[2px] rounded bg-[#0e1b2a]" style={{ left: `calc(${Math.min(100, meter.target)}% - 1px)` }} />}
        </div>
      )}
      {(sub || target) && (
        <div className="mt-2 text-[12px] leading-snug text-[#5a6b78]">
          {sub}{sub && target ? ' · ' : ''}{target && <span>target {target}</span>}
        </div>
      )}
    </>
  );
  const cls = 'block h-full rounded-[10px] bg-[#f7fafb] px-4 py-4';
  return to ? <Link to={to} className={`${cls} no-underline hover:bg-[#eef3f5]`}>{body}</Link> : <div className={cls}>{body}</div>;
}

// The alert pathway: each stage with its count and its share of the alerts raised.
function Pathway({ stages }) {
  const total = stages[0].n;
  return (
    <ol className="m-0 grid list-none gap-2 p-0 sm:grid-cols-[repeat(var(--n),minmax(0,1fr))]" style={{ '--n': stages.length }}>
      {stages.map((st, i) => (
        <li key={st.label} className="relative flex items-center gap-3 rounded-[10px] bg-[#f7fafb] px-4 py-3.5">
          <div className="min-w-0">
            <div className="text-[12px] font-semibold uppercase tracking-[.06em] text-[#5a6b78]">{st.label}</div>
            <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1">
              <span className="font-display text-[24px] font-semibold leading-none text-[#0e1b2a]">{st.n.toLocaleString()}</span>
              {st.status && <span className="whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold" style={{ background: st.status.bg, color: st.status.ink }}>{st.status.text}</span>}
            </div>
            <div className="mt-2 text-[12px] text-[#5a6b78]">
              {i === 0 ? 'in this period' : `${pct(st.n, total)} of raised${st.target ? ` · target ${st.target}` : ''}`}
            </div>
          </div>
          {i < stages.length - 1 && (
            <span aria-hidden="true" className="absolute -right-[13px] top-1/2 z-10 hidden h-6 w-6 -translate-y-1/2 place-items-center rounded-full border border-[#dfe7e9] bg-white text-[12px] text-[#5a6b78] sm:grid">→</span>
          )}
        </li>
      ))}
    </ol>
  );
}

// Alerts & follow-ups: the care team's work, in the order of a patient's journey after discharge.
function CareTab({ data }) {
  const { alerts: a, followups: f, contact: c, discharge_planning: p } = data;
  const showSources = can(SOURCE_ROLES);
  const T = CARE_TARGETS;
  const planPct = pctNum(p.complete, p.discharges);
  const bookedPct = pctNum(p.followup_booked, p.discharges);
  const screenedPct = pctNum(p.screened, p.discharges);
  const ackPct = pctNum(a.acknowledged, a.raised);
  const reviewedPct = pctNum(a.answered, a.raised);
  return (
    <>
      <div id="care-discharge" className="scroll-mt-4">
      <Section title="Discharge planning" sub={`${p.discharges.toLocaleString()} discharges in this period`}
        source={`Discharge checklists and social-needs answers recorded in Preventra by the care team; some items tick themselves once a caretaker or pharmacy is on file. Discharges come from the patient list.${sim(p.simulated, 'checklists were')}`}>
        <div className="grid gap-3 sm:grid-cols-3">
          <Kpi label="Plan complete" value={planPct === null ? '—' : `${planPct}%`} sub={`${p.complete} of ${p.discharges.toLocaleString()} discharges`}
            target={`${T.planComplete.min}%`} status={judge(planPct, T.planComplete)} meter={{ value: planPct, target: T.planComplete.min }} />
          <Kpi label="Follow-up booked" value={bookedPct === null ? '—' : `${bookedPct}%`} sub={`${p.followup_booked} of ${p.discharges.toLocaleString()} discharges`}
            target={`${T.followupBooked.min}%`} status={judge(bookedPct, T.followupBooked)} meter={{ value: bookedPct, target: T.followupBooked.min }} />
          <Kpi label="Social needs screened" value={screenedPct === null ? '—' : `${screenedPct}%`} sub={`${p.screened} of ${p.discharges.toLocaleString()} discharges`}
            target={`${T.needsScreened.min}%`} status={judge(screenedPct, T.needsScreened)} meter={{ value: screenedPct, target: T.needsScreened.min }} />
        </div>
        <div className="rounded-[10px] border border-[#eef2f4] px-4 py-4">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <h3 className="m-0 text-[12px] font-semibold uppercase tracking-[.06em] text-[#5a6b78]">Needs found at screening</h3>
            {p.screened > 0 && (
              <span className="text-[13px] text-[#1d3046]">
                <strong>{p.with_needs}</strong> of {p.screened} screened patients had at least one need · a patient can have more than one
              </span>
            )}
          </div>
          {p.needs.length ? (
            <ul className="m-0 mt-3 grid list-none gap-x-8 gap-y-3 p-0 sm:grid-cols-2">
              {p.needs.map((n) => (
                <li key={n.key}>
                  <div className="flex justify-between gap-3 text-sm">
                    <span className="text-[#1d3046]">{n.label}</span>
                    <span className="tabular-nums text-[#5a6b78]"><strong className="font-semibold text-[#0e1b2a]">{n.count}</strong> of {p.screened}</span>
                  </div>
                  <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[#edf2f4]">
                    <div className="h-full rounded-full bg-amber-600/70" style={{ width: `${p.screened ? Math.round((100 * n.count) / p.screened) : 0}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          ) : <p className="m-0 mt-2 text-sm text-[#5a6b78]">{p.screened ? 'None found.' : 'No one screened yet.'}</p>}
        </div>
      </Section>
      </div>

      <div id="care-monitoring" className="scroll-mt-4">
      <Section title="Remote monitoring" sub="Patients currently within their 30-day monitoring window"
        source={`In their 30 days now and Readings overdue after warning signs: the weekly readings Preventra holds for each patient, checked against the calendar. Check-ins sent from home and Check-ins flagged urgent: sent by patients and caretakers from the Preventra app.${c.monitored_simulated ? ` ${c.monitored_simulated.toLocaleString()} of the patients being monitored have readings from Preventra’s weekly monitoring simulator, not from the patient.` : ''}${c.checkins_simulated ? ` ${c.checkins_simulated.toLocaleString()} check-ins simulated by the demo setup script are not counted.` : ''}`}>
        <div className="grid gap-3 sm:grid-cols-3">
          <Kpi label="Currently monitored" value={c.monitored_now.toLocaleString()} sub={`${c.checkins.toLocaleString()} check-ins received`} />
          <Kpi label="No readings since warning sign" note="A warning sign was recorded and no reading has arrived since."
            value={c.overdue_now.toLocaleString()} tone={c.overdue_now ? 'red' : 'gray'} sub={c.overdue_now ? 'need contacting' : 'none waiting'}
            to="/patients?trend=NeedsAttention" />
          <Kpi label="Urgent check-ins" note="A check-in answer that needs assessing the same day."
            value={c.with_red_flags.toLocaleString()} tone={c.with_red_flags ? 'amber' : 'gray'} sub="flagged for same-day review" />
        </div>
      </Section>
      </div>

      <div id="care-alerts" className="scroll-mt-4">
      <Section title="Alerts" sub={a.unrouted ? `${a.unrouted} with no doctor to route to` : 'All routed to a doctor'}
        source={`Clinical alerts raised by Preventra’s early-warning forecast over each patient’s weekly readings (nightly, and at once after a check-in), routed to a doctor and acknowledged, answered or dismissed in the Clinician Console. Only alerts raised within a patient’s 30 days (plus a week) count.${sim(a.simulated, 'of them were')}`}>
        {a.raised > 0 ? (
          <>
            <Pathway stages={[
              { label: 'Raised', n: a.raised },
              { label: 'Acknowledged', n: a.acknowledged, target: `${T.acknowledged.min}%`, status: judge(ackPct, T.acknowledged) },
              { label: 'Reviewed by a clinician', n: a.answered, target: `${T.reviewed.min}%`, status: judge(reviewedPct, T.reviewed) },
            ]} />
            <div className="grid gap-3 sm:grid-cols-2">
              <Kpi label="Time to acknowledge" value={hours(a.median_hours_to_acknowledge)} sub="median, from alert"
                target={`${T.hoursToAck.max} h or less`} status={judge(a.median_hours_to_acknowledge, T.hoursToAck)} />
              <Kpi label="Time to clinician review" value={a.median_hours_to_answer == null ? '—' : hours(a.median_hours_to_answer)}
                sub={a.median_hours_to_answer == null ? 'no reviews yet' : 'median, from alert'} />
            </div>
          </>
        ) : <p className="m-0 text-[13px] text-[#5a6b78]">No alerts raised in this period.</p>}
        {showSources && a.simulated > 0 && <p className="m-0 text-[12px] text-[#5a6b78]">{a.simulated.toLocaleString()} simulated for the demo.</p>}
      </Section>
      </div>

      <div id="care-followups" className="scroll-mt-4">
      <Section title="Follow-ups"
        source={`Follow-up requests made in Preventra - by a doctor or nurse, from a reply to an alert, by a pharmacy or by the patient - and how a case manager closed them.${sim(f.simulated, 'of them were')}`}>
        <div className="grid gap-3 sm:grid-cols-2">
          <Kpi label="Requested" value={f.requested.toLocaleString()}
            sub={`${f.done.toLocaleString()} completed${f.median_days_to_done === null ? '' : ` · median ${plural(f.median_days_to_done, 'day')} to complete`}`}
            to="/follow-ups" />
          <Kpi label="Overdue now" note="Open more than 7 days." value={f.overdue.toLocaleString()} tone={f.overdue ? 'red' : 'gray'}
            sub={f.overdue ? 'open more than 7 days' : 'none waiting'} target="0" status={judge(f.overdue, T.overdueFollowups)}
            to="/follow-ups?view=overdue" />
        </div>
        <div className="rounded-[10px] border border-[#eef2f4] px-4 py-4">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <h3 className="m-0 text-[12px] font-semibold uppercase tracking-[.06em] text-[#5a6b78]">How completed follow-ups ended</h3>
            {f.done > 0 && <span className="text-[13px] text-[#1d3046]"><strong>{f.done}</strong> completed</span>}
          </div>
          {f.done ? (
            <ul className="m-0 mt-3 grid list-none gap-x-8 gap-y-3 p-0 sm:grid-cols-3">
              {f.outcomes.map((o) => (
                <li key={o.key}>
                  <div className="flex justify-between gap-3 text-sm">
                    <span className="text-[#1d3046]">{o.label}</span>
                    <span className="tabular-nums text-[#5a6b78]"><strong className="font-semibold text-[#0e1b2a]">{o.count}</strong> of {f.done}</span>
                  </div>
                  <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[#edf2f4]">
                    <div className={`h-full rounded-full ${o.key === 'unreachable' ? 'bg-red-600/70' : 'bg-[#1b4f8a]'}`} style={{ width: `${Math.round((100 * o.count) / f.done)}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          ) : <p className="m-0 mt-2 text-sm text-[#5a6b78]">None completed in this period.</p>}
        </div>
      </Section>
      </div>

      {data.mental_health && (
        <div id="care-mental" className="scroll-mt-4"><MentalHealth m={data.mental_health} days={data.days} /></div>
      )}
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
        <label htmlFor={id} className="text-sm font-medium text-[#1d3046]">{label}</label>
        <output htmlFor={id} className="text-sm font-semibold tabular-nums text-[#0e1b2a]">{display}</output>
      </div>
      <input id={id} type="range" min={min} max={max} step={step} value={value} list={list}
        aria-valuetext={valueText} onChange={(e) => onChange(Number(e.target.value))}
        className="w-full rounded accent-ns-navy focus:outline-none focus-visible:ring-2 focus-visible:ring-ns-navy/40" />
      <div className="flex justify-between text-xs text-[#5a6b78]"><span>{minLabel}</span><span>{maxLabel}</span></div>
      {children}
      {hint && <p className="text-xs text-[#5a6b78]">{hint}</p>}
    </div>
  );
}

// How a row's cost per readmission was found: by the body system of its patients' diagnoses, or the national average.
function PricedBy({ share }) {
  if (!can(SOURCE_ROLES)) return null;
  const text = share <= 0 ? 'by body system (AHRQ)' : share >= 1 ? 'national average'
    : `${Math.min(99, Math.max(1, Math.round(share * 100)))}% at national average`;
  return <div className="text-xs font-normal text-[#5a6b78]">{text}</div>;
}

const TABLE = 'min-w-full text-sm';
const HEAD = 'bg-[#f7fafb] text-left text-[11px] font-semibold uppercase tracking-[.06em] text-[#5a6b78]';
const NUM = 'px-4 py-3 text-right tabular-nums text-[#1d3046]';

const fixed = (v, d) => v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
// A count of readmissions for the break-even line: whole, but one decimal when it would round to 0
// while above it, so it never reads "0 of 3"; "under 0.1" below that.
const readmissionsShown = (v, d = 0) => (v > 0 && v < 0.05 ? 'under 0.1' : fixed(v, v > 0 && v < 0.5 ? Math.max(d, 1) : d));

// A short sum that reads left to right - blocks joined by − = - so a figure can be checked in your head.
// Each item: { value, label, how, tone } or an operator string.
function Equation({ items }) {
  return (
    <div className="flex flex-col items-stretch gap-2 md:flex-row">
      {items.map((it, i) => (typeof it === 'string' ? (
        <span key={i} aria-hidden="true" className="flex shrink-0 items-center justify-center font-display text-[20px] text-[#8a9aa6] md:w-5">{it}</span>
      ) : (
        <div key={i} className={`min-w-0 flex-1 basis-0 rounded-[10px] px-4 py-4 ${it.tone === 'result' ? 'bg-[#1b4f8a] text-white' : 'bg-[#f7fafb]'}`}>
          <div className={`whitespace-nowrap font-display text-[24px] font-semibold leading-none ${it.tone === 'result' ? '' : 'text-[#0e1b2a]'}`}>{it.value}</div>
          <div className={`mt-2 text-[13px] font-medium ${it.tone === 'result' ? 'text-white' : 'text-[#1d3046]'}`}>{it.label}</div>
          {it.how && <div className={`mt-1 text-[12px] leading-snug ${it.tone === 'result' ? 'text-white/75' : 'text-[#5a6b78]'}`}>{it.how}</div>}
        </div>
      )))}
    </div>
  );
}

// A headline figure in a flow card: large value, plain label, optional note. `hero` fills it blue.
function Figure({ value, label, note, hero }) {
  return (
    <div className={`rounded-[10px] px-5 py-4 ${hero ? 'bg-[#1b4f8a] text-white' : 'bg-[#f7fafb]'}`}>
      <div className={`whitespace-nowrap font-display text-[30px] font-semibold leading-none ${hero ? '' : 'text-[#0e1b2a]'}`}>{value}</div>
      <div className={`mt-2 text-[13px] font-medium ${hero ? 'text-white' : 'text-[#1d3046]'}`}>{label}</div>
      {note && <div className={`mt-1 text-[12px] leading-snug ${hero ? 'text-white/75' : 'text-[#5a6b78]'}`}>{note}</div>}
    </div>
  );
}

// A numbered walk-through: each step a value, what it is, and how it was reached.
function Steps({ rows }) {
  return (
    <ol className="m-0 list-none divide-y divide-[#f0f4f8] p-0">
      {rows.map((r, i) => (
        <li key={r.label} className={`grid grid-cols-[28px_1fr_auto] items-center gap-4 py-3 ${r.total ? 'font-semibold' : ''}`}>
          <span className={`grid h-7 w-7 place-items-center rounded-full text-[12px] font-semibold ${r.total ? 'bg-[#1b4f8a] text-white' : 'bg-[#edf2f4] text-[#1d3046]'}`}>{i + 1}</span>
          <span className="min-w-0">
            <span className="block text-[14px] text-[#0e1b2a]">{r.label}</span>
            {r.how && <span className="block text-[12px] font-normal text-[#5a6b78]">{r.how}</span>}
          </span>
          <span className="whitespace-nowrap text-right font-display text-[18px] font-semibold tabular-nums text-[#0e1b2a]">{r.value}</span>
        </li>
      ))}
    </ol>
  );
}

const dayMonth = (iso, days = 0) => {
  const d = new Date(`${iso}T00:00:00`); d.setDate(d.getDate() + days);
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
};

// Thousands of dollars, so a sum of them adds up on screen: $1,225K − $1,120K = $105K.
// Money for business readers: $105K, $1.225M (never "$1,225K"). Kept to the nearest $1K so a
// difference shown on screen ($1.225M − $1.12M = $105K) adds up.
const usdK = (v) => {
  if (v === null || v === undefined) return '—';
  const a = Math.abs(v), sign = v < 0 ? '−' : '';
  if (a >= 999_500) return `${sign}$${(Math.round(a / 1000) / 1000).toFixed(a >= 9_999_500 ? 2 : 3).replace(/\.?0+$/, '')}M`;
  return `${sign}$${Math.round(a / 1000).toLocaleString('en-US')}K`;
};

/**
 * The projection's arithmetic (roi_model.projected_by_group and break_even_effect): the same sums
 * projectedTotals() does for the Summary. Null when the API sends no by-diagnosis payload.
 */
function projection(s, what, dc) {
  const p = s.projected;
  const money = s.costs_shown;
  if (!p.by_group || !p.annual_range || !p.effect_range) return null;
  const typed = what.annual ?? String(p.default_annual_discharges);
  const n = Math.min(p.annual_range.input_max, Math.max(0, Math.floor(Number(typed) || 0)));
  const effectPct = what.effectPct ?? Math.round(p.effect_range.default * 100);
  const effect = effectPct / 100;
  const groups = p.by_group.map((g) => {
    const expected = n * p.readmission_rate * g.high_share_of_readmissions;
    const avoided = expected * effect;
    return { ...g, expected, avoided, gross: money ? avoided * g.cost_usd : null };
  });
  const avoided = groups.reduce((t, g) => t + g.avoided, 0);
  const expectedTotal = groups.reduce((t, g) => t + g.expected, 0);
  // To the nearest $1K, as shown, so costs avoided − programme cost = net on screen exactly.
  const toK = (v) => Math.round(v / 1000) * 1000;
  const gross = money ? toK(groups.reduce((t, g) => t + g.gross, 0)) : null;
  const enrolled = n * p.high_share_of_discharges;
  const delivery = money ? toK(enrolled * dc) : null;
  const weighted = groups.reduce((t, g) => t + g.high_share_of_readmissions * (g.cost_usd || 0), 0);
  return {
    p, money, typed, n, effectPct, groups, avoided, expectedTotal, gross, enrolled, delivery,
    net: money ? gross - delivery : null,
    breakEven: money && weighted > 0 ? (p.high_share_of_discharges * dc) / (p.readmission_rate * weighted) : null,
  };
}

/**
 * Savings (api/outcomes.py savings): the year's projection as one sum, the assumptions behind it,
 * what was measured at this hospital, and the by-diagnosis detail folded away. The server leaves
 * every dollar figure out for a role that cannot see costs (`costs_shown`).
 */
function Savings({ s, what }) {
  const m = s.measured;
  const p = s.projected;
  const money = s.costs_shown;
  const showSources = can(SOURCE_ROLES);
  const dc = money ? (what.deliveryCost ?? p.delivery_cost_usd) : null;
  const P = projection(s, what, dc);
  const ar = p.annual_range;
  const er = p.effect_range;
  const dr = p.delivery_cost_range_usd;
  const minGroup = m.min_group;
  const sourceName = (key) => s.sources.find((x) => x.key === key)?.source;
  const whole0 = (v) => (v > 0 && v < 1 ? oneDecimal(v) : Math.round(v).toLocaleString());
  const highPct = Math.round(p.high_share_of_discharges * 100);
  const enrolled = P ? Math.round(P.enrolled) : 0;
  const expected = P ? Math.round(P.expectedTotal) : 0;
  return (
    <>
      {P && P.groups.length > 0 && (
        <Section title="Projected annual savings"
          source="Published averages (AHRQ HCUP 2016-2020 rates; Leppin 2014; Project RED 2009), this hospital’s discharge scores, and each readmission priced by the body system of the patient’s principal diagnosis (AHRQ HCUP 2020) where the code allows, otherwise the national average.">
          <p className="m-0 text-[15px] leading-relaxed text-[#1d3046]">
            With <strong>{P.n.toLocaleString()} discharges a year</strong> and <strong>{P.effectPct}% fewer readmissions</strong> among
            high-risk patients, the programme {money
              ? <>{P.net >= 0 ? 'saves' : 'costs'} an estimated <strong>{usdK(Math.abs(P.net))} a year</strong> after its own costs.</>
              : <>prevents an estimated <strong>{whole0(P.avoided)} readmissions a year</strong>.</>}
            <span className="ml-2 rounded-full bg-[#edf2f4] px-2 py-0.5 align-middle text-[11px] font-semibold text-[#1d3046]">Projection</span>
          </p>
          <details className="group rounded-[10px] border border-[#eef2f4]">
            <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-[13px] font-medium text-[#21836d] [&::-webkit-details-marker]:hidden">
              <span aria-hidden="true" className="transition-transform group-open:rotate-90">▸</span> Adjust the assumptions
              <span className="ml-auto text-[12px] font-normal text-[#5a6b78]">{P.effectPct}% fewer · {P.n.toLocaleString()} discharges{money ? ` · ${usd(dc)} per patient` : ''}</span>
            </summary>
            <div className="border-t border-[#f0f4f8] px-4 py-4">
              <div className="grid gap-6 lg:grid-cols-3">
                <div className="space-y-3">
                  <RangeField id="effect-slider" label="Fewer readmissions"
                    min={Math.round(er.min * 100)} max={Math.round(er.max * 100)} step={Math.round(er.step * 100)}
                    value={P.effectPct} onChange={what.setEffectPct} list="effect-scenarios"
                    display={`${P.effectPct}%`} valueText={`${P.effectPct}% fewer readmissions`}
                    minLabel={`${Math.round(er.min * 100)}%`} maxLabel={`${Math.round(er.max * 100)}%`} />
                  <datalist id="effect-scenarios">
                    {p.scenarios.map((sc) => <option key={sc.key} value={Math.round(sc.effect * 100)} label={sc.label} />)}
                  </datalist>
                  <div role="group" aria-label="Published results" className="flex flex-wrap gap-2">
                    {p.scenarios.map((sc) => {
                      const scPct = Math.round(sc.effect * 100);
                      const on = P.effectPct === scPct;
                      return (
                        <button key={sc.key} type="button" aria-pressed={on} onClick={() => what.setEffectPct(scPct)}
                          className={`rounded-md px-2.5 py-1 text-xs font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-ns-navy/40 ${on ? 'bg-[#0e1b2a] text-white' : 'border border-[color:var(--p-line-strong)] text-[#1d3046] hover:bg-[#eef3f5]'}`}>
                          {sc.label} · {scPct}%
                        </button>
                      );
                    })}
                  </div>
                  {showSources && (
                    <ul className="space-y-0.5 text-xs text-[#5a6b78]">
                      {p.scenarios.map((sc) => (
                        <li key={sc.key}>{sc.label}, {Math.round(sc.effect * 100)}%: {sc.basis} ({sourceName(sc.source)})</li>
                      ))}
                    </ul>
                  )}
                </div>
                <RangeField id="annual-discharges-slider" label="Discharges a year"
                  min={ar.min} max={ar.max} step={ar.step} value={Math.min(ar.max, P.n)} onChange={(v) => what.setAnnual(String(v))}
                  display={P.n.toLocaleString()} valueText={`${P.n.toLocaleString()} discharges a year`}
                  minLabel={ar.min.toLocaleString()} maxLabel={ar.max.toLocaleString()}
                  hint={P.n > ar.max ? `The slider stops at ${ar.max.toLocaleString()}; type a larger number in the box.` : null}>
                  <input id="annual-discharges" type="number" inputMode="numeric" min={ar.min} max={ar.input_max} step="100"
                    value={P.typed} onChange={(e) => what.setAnnual(e.target.value)} aria-label="Discharges a year, typed"
                    className="w-32 rounded-lg border border-gray-300 px-2.5 py-1.5 text-sm tabular-nums focus:outline-none focus-visible:ring-2 focus-visible:ring-ns-navy/40" />
                </RangeField>
                {money && dr && (
                  <RangeField id="delivery-cost-slider" label="Programme cost per patient"
                    min={dr.min} max={dr.max} step={dr.step} value={Math.min(dr.max, dc)} onChange={what.setDeliveryCost}
                    display={usd(dc)} valueText={`${usd(dc)} per patient`}
                    minLabel={usd(dr.min)} maxLabel={usd(dr.max)} hint={`Default ${usd(p.delivery_cost_usd)}.`} />
                )}
              </div>
              <p className="sr-only" aria-live="polite">
                {P.effectPct}% fewer readmissions: {whole0(P.avoided)} prevented a year{money ? `, net ${usdK(P.net)}` : ''}.
              </p>
            </div>
          </details>
          {money ? (
            <div className="grid gap-3 sm:grid-cols-3">
              <Figure value={usdK(P.gross)} label="Readmission costs avoided" note={`${whole0(P.avoided)} readmissions prevented`} />
              <Figure value={usdK(P.delivery)} label="Programme cost" note={`${enrolled.toLocaleString()} patients enrolled`} />
              <Figure value={usdK(P.net)} label={P.net >= 0 ? 'Net savings a year' : 'Net cost a year'} note="costs avoided minus programme cost" hero />
            </div>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              <Figure value={expected.toLocaleString()} label="Readmissions expected" note={`among ${enrolled.toLocaleString()} high-risk patients`} />
              <Figure value={whole0(P.avoided)} label="Readmissions prevented a year" hero />
            </div>
          )}
          <details className="group rounded-[10px] border border-[#eef2f4]">
            <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-3 text-[13px] font-medium text-[#21836d] [&::-webkit-details-marker]:hidden">
              <span aria-hidden="true" className="transition-transform group-open:rotate-90">▸</span> How this is calculated
            </summary>
            <div className="border-t border-[#f0f4f8] px-4 pb-2">
              <Steps rows={[
                { label: 'High-risk patients enrolled', how: `${highPct}% of ${P.n.toLocaleString()} discharges a year`, value: enrolled.toLocaleString() },
                { label: 'Readmissions expected among them', how: 'at national 30-day readmission rates', value: expected.toLocaleString() },
                { label: 'Readmissions prevented', how: `${P.effectPct}% of ${expected.toLocaleString()}`, value: whole0(P.avoided) },
                ...(money ? [
                  { label: 'Readmission costs avoided', how: `${whole0(P.avoided)} × ${P.avoided > 0 ? usd(P.gross / P.avoided) : '—'} average cost of a readmission`, value: usdK(P.gross) },
                  { label: 'Programme cost', how: `${enrolled.toLocaleString()} patients × ${usd(dc)} each`, value: `− ${usdK(P.delivery)}` },
                  { label: P.net >= 0 ? 'Net savings a year' : 'Net cost a year', how: `${usdK(P.gross)} − ${usdK(P.delivery)}`, value: usdK(P.net), total: true },
                ] : []),
              ]} />
              {money && P.breakEven !== null && (
                <p className="m-0 pb-2 text-[12px] text-[#5a6b78]">
                  {P.breakEven === 0 ? 'Costs nothing to deliver, so it pays for itself at any reduction.'
                    : P.breakEven > er.max ? `Doesn’t pay for itself even at ${Math.round(er.max * 100)}% fewer readmissions.`
                      : `Break-even: the programme pays for itself once readmissions fall by ${Math.ceil(P.breakEven * 100)}% or more.`}
                </p>
              )}
            </div>
          </details>
          {showSources && (
            <p className="m-0 text-xs text-[#5a6b78]">
              An estimate from published national averages, all payers{money ? `, in ${p.usd_price_year} dollars` : ''} - not this hospital’s own figures.
            </p>
          )}
        </Section>
      )}
      {P && !P.groups.length && (
        <Section title="Projected annual savings">
          <p className="m-0 text-sm text-[#1d3046]">No high-risk discharges among this hospital’s scored discharges, so nothing is projected.</p>
        </Section>
      )}

      <Section title="Measured at this hospital"
        source="Every discharge with a known 30-day outcome here, against what its discharge score predicted, split by diagnosis group.">
        {showSources && m.demo > 0 && (
          <p className={NOTE}>
            <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
            <span>
              {m.demo.toLocaleString()} of these outcomes are simulated demo data
              {m.demo_effect !== null && m.demo_effect !== undefined ? `, drawn ${Math.round(m.demo_effect * 100)}% below predicted` : ''} - this shows how the section reads, not a result.
            </span>
          </p>
        )}
        {!m.enough ? (
          <p className="m-0 text-[13px] text-[#1d3046]">
            Appears once at least {minGroup} discharges have a finished 30-day outcome. So far: {m.known.toLocaleString()}.
          </p>
        ) : (
          <Equation items={[
            { value: whole0(m.expected), label: 'readmissions predicted', how: `for ${m.known.toLocaleString()} patients with a known outcome` },
            '−',
            { value: m.observed.toLocaleString(), label: 'readmissions that happened' },
            '=',
            { value: m.avoided > 0 ? whole0(m.avoided) : '0', label: m.avoided > 0 ? 'fewer than predicted' : 'none fewer than predicted', tone: 'result' },
          ]} />
        )}
      </Section>

      {m.enough && (m.by_group?.length > 0 || m.other) && (
        <Section title="Measured, by diagnosis" collapsible defaultOpen={false}>
          <div className="overflow-x-auto rounded-[10px] border border-[#eef2f4]">
            <table className={TABLE}>
              <thead className={HEAD}>
                <tr>
                  <th scope="col" className="px-4 py-3">Diagnosis group</th>
                  <th scope="col" className="px-4 py-3 text-right">Patients</th>
                  <th scope="col" className="px-4 py-3 text-right">Predicted</th>
                  <th scope="col" className="px-4 py-3 text-right">Readmitted</th>
                  <th scope="col" className="px-4 py-3 text-right">Fewer than predicted</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#f0f4f8]">
                {[...(m.by_group || []), ...(m.other ? [m.other] : []), { key: 'all', label: 'All', ...m }].map((g) => (
                  <tr key={g.key} className={g.key === 'all' ? 'font-semibold' : ''}>
                    <th scope="row" className="px-4 py-3 text-left font-medium text-[#0e1b2a]">
                      <span className="inline-flex items-center gap-1">
                        {g.label}
                        {g.key === 'other' && (
                          <SourceNote label={`What “${g.label}” includes`} fixed>
                            Includes {g.groups.map((x) => x.label).join(', ')}: each fewer than {minGroup} known outcomes, or hidden with them so they cannot be worked out from the total.
                          </SourceNote>
                        )}
                      </span>
                    </th>
                    <td className={NUM}>{g.known.toLocaleString()}</td>
                    <td className={NUM}>{whole0(g.expected)}</td>
                    <td className={NUM}>{g.observed.toLocaleString()}</td>
                    <td className={NUM}>{whole0(g.avoided)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>
      )}

      {P && P.groups.length > 0 && (
        <Section title="Projected, by diagnosis" collapsible defaultOpen={false}>
          <div className="overflow-x-auto rounded-[10px] border border-[#eef2f4]">
            <table className={TABLE}>
              <thead className={HEAD}>
                <tr>
                  <th scope="col" className="px-4 py-3">Diagnosis group</th>
                  <th scope="col" className="px-4 py-3 text-right">Readmissions expected</th>
                  <th scope="col" className="px-4 py-3 text-right">Prevented</th>
                  {money && <th scope="col" className="px-4 py-3 text-right">Cost per readmission</th>}
                  {money && <th scope="col" className="px-4 py-3 text-right">Costs avoided</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-[#f0f4f8]">
                {P.groups.map((g) => (
                  <tr key={g.key}>
                    <th scope="row" className="px-4 py-3 text-left font-medium text-[#0e1b2a]">
                      <span className="inline-flex items-center gap-1">
                        {g.label}
                        {g.key === 'other' && (
                          <SourceNote label={`What “${g.label}” includes`} fixed>
                            Includes {g.groups.map((x) => x.label).join(', ')}: each fewer than {minGroup} High-band discharges, or hidden with them so they cannot be worked out from the total.
                          </SourceNote>
                        )}
                      </span>
                    </th>
                    <td className={NUM}>{Math.round(g.expected).toLocaleString()}</td>
                    <td className={NUM}>{whole0(g.avoided)}</td>
                    {money && <td className={NUM}>{usd(g.cost_usd)}<PricedBy share={g.national_share} /></td>}
                    {money && <td className={NUM}>{usdK(g.gross)}</td>}
                  </tr>
                ))}
                {!(P.groups.length === 1 && P.groups[0].key === 'all') && (
                  <tr className="font-semibold">
                    <th scope="row" className="px-4 py-3 text-left text-[#0e1b2a]">All</th>
                    <td className={NUM}>{Math.round(P.expectedTotal).toLocaleString()}</td>
                    <td className={NUM}>{whole0(P.avoided)}</td>
                    {money && <td className={NUM}>—</td>}
                    {money && <td className={NUM}>{usdK(P.gross)}</td>}
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </Section>
      )}

      {showSources && (
        <Section title="Where these figures come from" collapsible defaultOpen={false}>
          <ol className="list-decimal space-y-1 pl-5 text-xs text-[#5a6b78]">
            {s.sources.map((src) => (
              <li key={src.key}>
                <strong>{src.figure}</strong> - {src.what}. {src.source}{src.year ? `, data from ${src.year}` : ''}.
                {src.url && <> <a href={src.url} target="_blank" rel="noopener noreferrer" className="text-[#0e1b2a] underline">source</a></>}
              </li>
            ))}
          </ol>
          {money && p.body_system_costs_usd && (
            <div>
              <h4 className="text-xs font-semibold text-[#1d3046]">Readmission cost by body system (AHRQ HCUP Statistical Brief #304, Figure 2, 2020)</h4>
              <ul className="mt-1 grid gap-x-6 gap-y-0.5 text-xs text-[#5a6b78] sm:grid-cols-2 lg:grid-cols-3">
                {p.body_system_costs_usd.map((b) => (
                  <li key={b.key} className="flex justify-between gap-3"><span>{b.label}</span><span className="tabular-nums">{usd(b.cost)}</span></li>
                ))}
              </ul>
            </div>
          )}
        </Section>
      )}
    </>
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
      sub={`Mood screening from weekly check-ins, last ${days} days. Screening flags risk; it is not a diagnosis and does not change risk scores.`}
      source={`Mood questions (PHQ-2, PHQ-8) patients answered in their weekly check-ins; Referred counts behavioral health follow-up requests.${m.simulated ? ` ${m.simulated.toLocaleString()} patients’ answers were simulated by the demo setup script.` : ''}`}>
      <div className="grid gap-3 sm:grid-cols-3">
        <Kpi label="Patients screened" note="Answered the PHQ-2 mood questions at least once." value={m.screened.toLocaleString()}
          sub={showSources && m.simulated ? `${m.simulated} with simulated demo answers` : 'in weekly check-ins'} />
        <Kpi label="Screened positive" note="PHQ-2 score of 3 or more. Moderate or worse: PHQ-8 score of 10 or more."
          value={m.positive.toLocaleString()} tone={m.positive ? 'amber' : 'gray'}
          sub={`${pct(m.positive, m.screened)} of those screened · ${m.moderate_or_worse} moderate or worse`} />
        <Kpi label="Referred" note="Behavioural health follow-ups requested." value={m.referred.toLocaleString()}
          sub={m.positive ? `${pct(m.referred, m.positive)} of those screening positive` : 'behavioural health follow-ups'} to="/follow-ups" />
      </div>

      {compare && (
        <div className="grid gap-3 sm:grid-cols-2">
          {[['positive', 'Screened positive'], ['negative', 'Screened negative']].map(([k, label]) => {
            const b = m.by_screen[k];
            return (
              <div key={k} className="rounded-[10px] border border-[#eef2f4] p-4">
                <div className="text-[12px] font-semibold uppercase tracking-[.06em] text-[#5a6b78]">{label}: readmitted within 30 days</div>
                <div className="mt-2 font-display text-[24px] font-semibold leading-none text-[#0e1b2a]">{rate(b.observed_rate)}</div>
                <div className="mt-2 text-[12px] text-[#5a6b78]">{b.known} patients · {rate(b.expected_rate)} predicted</div>
              </div>
            );
          })}
        </div>
      )}

      {showSources && (
        <p className={NOTE}>
          <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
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
  const range = normalRange(o);
  return (
    <Section title="Readmissions" hideHeading
      sub={showSources
        ? 'Predicted is the average discharge score - the model is calibrated, so a band’s scores are its predicted rate. All discharges with a known 30-day outcome, not only the period above.'
        : 'All discharges with a known 30-day outcome, not only the period above.'}
      source={`Outcomes come from the hospital’s own records - a later admission within 30 days, or none by day 30 (${plural(r.sources.records, 'outcome')}) - and from the care team’s record on each patient’s page (${r.sources.care_team}).${r.demo > 0 ? ` ${r.demo.toLocaleString()} are demo outcomes generated by the demo setup script from each patient’s risk score.` : ''} Expected: the model’s discharge risk scores.`}>
      {showSources && r.demo > 0 && (
        <p className={NOTE}>
          <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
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
      {o.known > 0 ? (() => {
        const last = r.trend?.weekly?.[r.trend.weekly.length - 1];
        // The patients the figure covers, by discharge date, when they are exactly the graph's month.
        const window = last && last.known === o.known && r.trend.since && r.trend.until
          ? `${dayMonth(r.trend.since, -30)} – ${dayMonth(r.trend.until, -30)}` : null;
        const rel = o.expected_rate ? Math.round((1 - o.observed_rate / o.expected_rate) * 100) : 0;
        return (
          <section aria-label="Main finding" className={`${CARD} flex flex-col gap-4 px-6 py-5`}>
            <h2 className="m-0 font-display text-[16px] font-semibold text-[#0e1b2a]">30-day readmissions</h2>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Figure value={o.known.toLocaleString()} label="Patients discharged" note={window} />
              <Figure value={whole(o.observed_rate)} label="Readmitted within 30 days" />
              <Figure value={whole(o.expected_rate)} label="Predicted by the risk model" />
              <Figure value={rel > 0 ? `${rel}% fewer` : rel < 0 ? `${-rel}% more` : 'As predicted'} label="Readmissions than predicted" hero />
            </div>
          </section>
        );
      })() : (
        <section className={`${CARD} px-6 py-5`}><p className="m-0 text-[13px] text-[#5a6b78]">No finished 30-day outcomes yet.</p></section>
      )}
      {showSources && (
        <p className="text-xs text-[#5a6b78]">
          Outcome known for {o.known.toLocaleString()} of {r.past_30_days.toLocaleString()} discharges past their 30 days or already back.
        </p>
      )}

      <section className={`${CARD} px-6 py-5`}>
        <h2 className="m-0 font-display text-[16px] font-semibold text-[#0e1b2a]">By risk group</h2>
        <p className="m-0 mt-1 text-[13px] text-[#5a6b78]">Patients grouped by their risk at discharge.</p>
        <div className="mt-4 overflow-x-auto">
          <table className="min-w-full text-sm">
            <thead className={HEAD}>
              <tr>
                <th scope="col" className="px-4 py-3">Risk group</th>
                <th scope="col" className="px-4 py-3 text-right">Readmitted</th>
                <th scope="col" className="w-[50%] px-4 py-3">Actual vs predicted rate</th>
                {showSources && <th scope="col" className="px-4 py-3 text-right">Actual ÷ predicted</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-[#f0f4f8]">
              {(() => {
                const rows = [...r.bands, { band: 'All', ...o }];
                const top = Math.max(10, ...rows.flatMap((b) => [b.observed_rate || 0, b.expected_rate || 0]));
                const scale = Math.ceil(top / 10) * 10;
                const colour = { High: '#c62828', Medium: '#b45309', Low: '#2e7d32', All: '#1b4f8a' };
                return rows.map((b) => (
                  <tr key={b.band} className={b.band === 'All' ? 'font-semibold' : ''}>
                    <th scope="row" className="px-4 py-3 text-left font-medium text-[#0e1b2a]">
                      <span className="inline-flex items-center gap-2">
                        {b.band !== 'All' && <span aria-hidden="true" className="h-2.5 w-2.5 rounded-full" style={{ background: colour[b.band] }} />}
                        {b.band === 'All' ? 'All patients' : b.band}
                      </span>
                    </th>
                    <td className={NUM}>{b.readmitted.toLocaleString()} <span className="text-[#5a6b78]">of {b.known.toLocaleString()}</span></td>
                    <td className="px-4 py-3">
                      {b.known ? (
                        <div className="flex items-center gap-3">
                          <div className="relative h-2.5 flex-1 rounded-full bg-[#edf2f4]">
                            <div className="h-full rounded-full" style={{ width: `${(100 * (b.observed_rate || 0)) / scale}%`, background: colour[b.band] }} />
                            <div aria-hidden="true" className="absolute -top-1 h-[18px] w-[2px] bg-[#0e1b2a]" style={{ left: `${(100 * (b.expected_rate || 0)) / scale}%` }} />
                          </div>
                          <span className="w-[110px] shrink-0 text-right tabular-nums text-[#1d3046]">
                            <strong className="text-[#0e1b2a]">{whole(b.observed_rate)}</strong> <span className="text-[#5a6b78]">vs {whole(b.expected_rate)}</span>
                          </span>
                        </div>
                      ) : <span className="text-[#5a6b78]">—</span>}
                    </td>
                    {showSources && <td className={NUM}>{ratioText(b.ratio)}</td>}
                  </tr>
                ));
              })()}
            </tbody>
          </table>
        </div>
      </section>

      {showSources && (
        <p className={NOTE}>
          <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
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
        <span className="text-[#1d3046]">{label}</span>
        <span className="text-right text-xs text-[#5a6b78]">{HIDDEN[cell.hidden]}</span>
      </li>
    );
  }
  return (
    <li>
      <div className="flex justify-between text-sm"><span className="text-[#1d3046]">{label}</span>
        <span className="font-semibold text-[#0e1b2a]">{rate(cell.observed_rate)} <span className="font-normal text-[#5a6b78]">· {cell.readmitted.toLocaleString()} of {cell.known.toLocaleString()}</span></span></div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[#edf2f4]"><div className="h-full rounded-full bg-[#1b4f8a]" style={{ width: `${Math.min(100, Math.round(cell.observed_rate || 0))}%` }} /></div>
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
      <Section title="Who comes back"
        source={`The known outcomes counted under Readmissions above. ${WHO_SOURCE}`}>
        <p className={NOTE}>
          <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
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
  const share = (x) => (x.reported === 0 ? <span className="text-xs text-[#5a6b78]">not reported</span>
    : <>{rate(x.share)} <span className="text-xs text-[#5a6b78]">· {x.with.toLocaleString()} of {x.reported.toLocaleString()}</span></>);
  return (
    <>
      {showSources && d.demo > 0 && (
        <p className={NOTE}>
          <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
          <span>
            {d.demo.toLocaleString()} of these outcomes are simulated demo data, and so are their weekly readings. Both come
            from the same risk scores, so differences between readmitted and not readmitted are built into the data, not
            found in it.
          </span>
        </p>
      )}
      <Section title="Readmissions by patient group" collapsible defaultOpen={false}
        source={`The known outcomes counted under Readmissions above${d.demo > 0 ? `, ${d.demo.toLocaleString()} of them demo outcomes generated by the demo setup script from each patient’s risk score` : ''}. ${WHO_SOURCE}`}
        sub={`30-day readmission rate by group. Overall: ${rate(d.overall.observed_rate)}. Groups of fewer than ${d.min_group ?? 11} patients are hidden for privacy, so a column may not add up to ${d.known.toLocaleString()}.`}>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {d.who.map((dim) => (
            <section key={dim.key} className="rounded-[10px] border border-[#eef2f4] p-4">
              <h3 className="text-sm font-semibold text-[#0e1b2a]">{dim.label}</h3>
              <ul className="mt-3 space-y-2.5">
                {dim.groups.filter((g) => g.hidden || g.known).map((g) => <GroupRow key={g.key} label={g.label} cell={g} />)}
              </ul>
            </section>
          ))}
        </div>
        {showSources && (
          <p className={NOTE}>
            <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
            <span>
              “Not recorded” is a group of its own, never dropped: insurance and where the patient went come from the hospital’s
              records or the model’s stored inputs. A group of fewer than 11 patients is never shown; when one is hidden, the next
              smallest is hidden too, so it cannot be worked out from the total. A difference says these things went together,
              not that one caused the other.
            </span>
          </p>
        )}
      </Section>

      <Section title="Readmissions by condition" sub="30-day readmission rate with and without each condition." collapsible
        source="Diagnoses on the hospital’s records (ingested admissions), otherwise the conditions on the patient list, sorted into Preventra’s monitoring groups.">
        {mix.known === null ? (
          <p className={NOTE}>
            <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
            <span>Hidden: fewer than 11 discharges have, or lack, diagnoses on record, so any comparison could be used to pick them out.</span>
          </p>
        ) : mix.conditions.length ? (
          <div className="overflow-x-auto rounded-[10px] border border-[#eef2f4]">
            <table className="min-w-full text-sm">
              <thead className={HEAD}>
                <tr>
                  <th scope="col" className="px-4 py-3">Condition</th>
                  <th scope="col" className="px-4 py-3 text-right">With condition</th>
                  <th scope="col" className="px-4 py-3 text-right">Without condition</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#f0f4f8]">
                {mix.conditions.map((c) => (
                  <tr key={c.key}>
                    <th scope="row" className="px-4 py-3 text-left font-medium text-[#0e1b2a]">{c.label}</th>
                    {c.hidden ? (
                      <td colSpan={2} className="px-4 py-3 text-right text-xs text-[#5a6b78]">
                        {c.hidden === 'complement' ? 'Hidden with a smaller group so neither can be worked out' : 'Fewer than 11 patients with or without it - hidden'}
                      </td>
                    ) : [c.with, c.without].map((x, i) => (
                      <td key={i} className="px-4 py-3 text-right text-[#1d3046]">
                        {rate(x.observed_rate)} <span className="text-xs text-[#5a6b78]">· {x.readmitted.toLocaleString()} of {x.known.toLocaleString()}</span>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="text-sm text-[#5a6b78]">No condition matched these patients’ diagnoses.</p>}
        {mix.known !== null && mix.unknown !== 0 && (
          <p className="text-sm text-[#5a6b78]">{shown(mix.unknown)} discharges with no diagnoses on record are left out.</p>
        )}
      </Section>

      <Section title="Warning signs before readmission" collapsible defaultOpen={false}
        source={`Each patient’s last weekly reading held in Preventra before the day they came back or day 30 - from the hospital’s feed for ingested admissions, otherwise Preventra’s weekly monitoring.${withheld ? '' : lr.simulated === null ? ' Some are simulated.' : lr.simulated ? ` ${lr.simulated.toLocaleString()} of these readings are simulated.` : ''}`}
        sub="Warning signs at the last weekly reading before readmission or day 30.">
        {!withheld && (
          <p className="text-sm text-[#1d3046]">
            {side('Readmitted', lr.readmitted)} {side('Not readmitted', lr.not_readmitted)}
          </p>
        )}
        {withheld ? (
          <p className={NOTE}>
            <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
            <span>Hidden: fewer than 11 patients are in one of the groups (with or without a reading, or readmitted with no date), so showing the rest could be used to pick them out.</span>
          </p>
        ) : lr.hidden ? (
          <p className={NOTE}>
            <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
            <span>Not enough patients with readings to compare yet: at least {d.min_group} are needed in each group.</span>
          </p>
        ) : (
          <div className="overflow-x-auto rounded-[10px] border border-[#eef2f4]">
            <table className="min-w-full text-sm">
              <thead className={HEAD}>
                <tr>
                  <th scope="col" className="px-4 py-3">Warning sign</th>
                  <th scope="col" className="px-4 py-3 text-right">Readmitted</th>
                  <th scope="col" className="px-4 py-3 text-right">Not readmitted</th>
                  <th scope="col" className="px-4 py-3 text-right" title="How many times more common the sign was among patients who came back">Times as common in readmitted</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#f0f4f8]">
                {lr.signs.map((x) => (
                  <tr key={x.key}>
                    <th scope="row" className="px-4 py-3 text-left font-medium text-[#0e1b2a]">
                      {x.label}
                      <div className="text-xs font-normal text-[#5a6b78]">{x.detail}</div>
                    </th>
                    {x.hidden ? (
                      <td colSpan={3} className="px-4 py-3 text-right text-xs text-[#5a6b78]">A group of fewer than 11 - hidden</td>
                    ) : (
                      <>
                        <td className="px-4 py-3 text-right text-[#1d3046]">{share(x.readmitted)}</td>
                        <td className="px-4 py-3 text-right text-[#1d3046]">{share(x.not_readmitted)}</td>
                        <td className="px-4 py-3 text-right text-[#1d3046]">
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
          <p className="text-sm text-[#5a6b78]">{shown(lr.undated)} readmissions with no date are left out: their readings cannot be split into before and after.</p>
        )}
        {showSources && !withheld && lr.simulated !== 0 && (
          <p className="text-sm text-[#5a6b78]">
            {lr.simulated === null ? 'Some' : lr.simulated.toLocaleString()} of these last readings are simulated demo data, not readings from patients.
          </p>
        )}
        {showSources && !withheld && !lr.hidden && (
          <p className={NOTE}>
            <Info size={16} className="mt-0.5 shrink-0 text-[#5a6b78]" />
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
