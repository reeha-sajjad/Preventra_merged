import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Users, AlertCircle, ArrowUp, ArrowDown, TrendingUp, Bell, Stethoscope, HeartPulse,
  CalendarCheck, ClipboardList, Building,
} from 'lucide-react';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';
import { getOverview, getSummaryHistory } from '../api';

import Tile from '../components/shared/KpiTile';
/**
 * How is my hospital doing? For hospital admins, case managers and the
 * superadmin; an insurer gets the same page over its own members. Doctors and
 * nurses never reach it - they land on their own patient list.
 *
 * Counts only (api/hospital.py). Every tile that can be acted on links to the
 * patient list already filtered to the patients it counts.
 */
// Summary tiles: the shared KpiTile, drawn as GLP-1's KPICard.
function Skeleton() {
  return (
    <div className="p-4 sm:p-6 max-w-7xl mx-auto space-y-6 animate-pulse">
      <div className="h-8 w-64 rounded bg-gray-200" />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {[...Array(8)].map((_, i) => <div key={i} className="h-28 rounded-lg bg-gray-100" />)}
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="h-56 rounded-xl bg-gray-100" /><div className="h-56 rounded-xl bg-gray-100" />
      </div>
    </div>
  );
}

/**
 * High-risk patients being monitored on each of the last 12 weekly points (api/risk_history.py;
 * moved here from the old Analytics page). The line is red when the latest point has more than the
 * first one shown, green otherwise.
 */
function HighRiskTrend() {
  const [history, setHistory] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    getSummaryHistory()
      .then((h) => { if (live) setHistory(Array.isArray(h) ? h : []); })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, []);
  const rising = history && history.length >= 2 && history[history.length - 1].high_count > history[0].high_count;
  const colour = rising ? '#C0392B' : '#1E7D44';
  const counts = (history || []).map((h) => h.high_count);
  const yMin = counts.length ? Math.max(0, Math.floor((Math.min(...counts) - 5) / 10) * 10) : 0;
  const yMax = counts.length ? Math.ceil((Math.max(...counts) + 5) / 10) * 10 : 10;
  const yStep = yMax - yMin > 60 ? 20 : 10;
  const yTicks = Array.from({ length: Math.floor((yMax - yMin) / yStep) + 1 }, (_, i) => yMin + i * yStep);
  return (
    <section className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
      <h2 className="text-base font-semibold text-ns-navy">High-risk population trend</h2>
      <p className="text-xs text-gray-500">High-risk patients being monitored each week</p>
      <div className="mt-4 h-48">
        {failed ? <p className="text-sm text-gray-500">The trend couldn’t load.</p>
          : !history ? <div className="h-full animate-pulse rounded-lg bg-gray-100" />
          : history.length < 2 ? <p className="text-sm text-gray-500">A trend appears once patients are being monitored.</p>
          : (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={history} margin={{ top: 8, right: 16, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#f0f0f0" />
                <XAxis dataKey="week_label" tick={{ fill: '#6b7280', fontSize: 12 }} axisLine={false} tickLine={false} padding={{ left: 12, right: 12 }} />
                <YAxis domain={[yMin, yMax]} ticks={yTicks} allowDecimals={false} tick={{ fill: '#6b7280', fontSize: 12 }} axisLine={false} tickLine={false} />
                <Tooltip contentStyle={{ borderRadius: 8, border: '1px solid #e5e7eb', fontSize: 13 }} />
                <Line type="monotone" dataKey="high_count" name="High-risk patients" stroke={colour} strokeWidth={3}
                  dot={{ fill: colour, strokeWidth: 2, r: 4 }} activeDot={{ r: 6, fill: colour, strokeWidth: 0 }} />
              </LineChart>
            </ResponsiveContainer>
          )}
      </div>
    </section>
  );
}

export default function Overview() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let live = true;
    getOverview()
      .then((d) => { if (live) setData(d); })
      .catch((e) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, []);

  if (error) {
    return (
      <div className="p-4 sm:p-6 max-w-7xl mx-auto">
        <div className="bg-red-50 border border-red-200 rounded-xl p-4 flex items-start gap-3 text-red-800">
          <AlertCircle size={20} className="mt-0.5 shrink-0" />
          <div><div className="font-semibold">Failed to load the overview</div>
            <div className="text-sm mt-0.5 text-red-600">{error}</div></div>
        </div>
      </div>
    );
  }
  if (!data) return <Skeleton />;

  const total = data.total_patients || 0;
  const bands = data.bands || { High: 0, Medium: 0, Low: 0 };
  const isInsurer = data.staff === null;
  const pct = (n) => (total ? Math.round((n / total) * 100) : 0);

  return (
    <div className="p-4 sm:p-6 max-w-7xl mx-auto space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ns-navy flex items-center gap-2">
            <Building size={24} className="text-gray-400" />
            {data.hospital?.name || (isInsurer ? 'Your members' : 'All hospitals')}
          </h1>
          <p className="text-sm text-gray-500 mt-1">
            {isInsurer ? 'Readmission risk across your members, in every hospital.'
              : 'Readmission risk, alerts and care-team coverage for your patients.'}
          </p>
        </div>
        {data.batch_date && (
          <div className="rounded-full border bg-white px-3 py-1.5 text-sm text-gray-500">
            Batch date: <strong>{data.batch_date}</strong>
          </div>
        )}
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile icon={Users} label="Patients" value={total.toLocaleString()} sub="in the latest batch" to="/patients" />
        <Tile icon={AlertCircle} label="High readmission risk" tone="red" value={bands.High.toLocaleString()}
          to="/patients?filter=High"
          sub={data.high_delta
            ? <span className="inline-flex items-center gap-0.5">
                {data.high_delta > 0 ? <ArrowUp size={12} /> : <ArrowDown size={12} />}
                {Math.abs(data.high_delta)} since the previous batch
              </span>
            : 'no change since the previous batch'} />
        <Tile icon={TrendingUp} label="Needs attention" tone="red" value={data.needs_attention.toLocaleString()}
          sub="risk rising since discharge" to="/patients?trend=NeedsAttention" />
        <Tile icon={Bell} label="Open alerts" tone="amber" value={data.open_alerts.toLocaleString()}
          sub="risk increases and clinical alerts" />
              {data.staff ? (<>
        <Tile icon={Stethoscope} label="Doctors" tone={data.no_doctor ? 'amber' : 'green'}
          value={data.staff.doctors.toLocaleString()}
          sub={data.no_doctor ? `${data.no_doctor.toLocaleString()} patient${data.no_doctor === 1 ? '' : 's'} without a doctor` : 'All patients assigned'}
          to="/staff" />
        <Tile icon={HeartPulse} label="Hospital nurses" tone={data.no_nurse ? 'amber' : 'green'}
          value={data.staff.nurses.toLocaleString()}
          sub={data.no_nurse ? `${data.no_nurse.toLocaleString()} patient${data.no_nurse === 1 ? '' : 's'} without a nurse` : 'All patients assigned'}
          to="/staff" />
      </>) : (<>
        <Tile icon={Stethoscope} label="No doctor assigned" tone={data.no_doctor ? 'amber' : 'green'}
          value={data.no_doctor.toLocaleString()} sub={`${pct(data.no_doctor)}% of patients`}
          to="/patients?unassigned=doctor" />
        <Tile icon={HeartPulse} label="No nurse assigned" tone={data.no_nurse ? 'amber' : 'green'}
          value={data.no_nurse.toLocaleString()} sub={`${pct(data.no_nurse)}% of patients`}
          to="/patients?unassigned=nurse" />
      </>)}
        <Tile icon={CalendarCheck} label="Discharged in 30 days" value={data.discharged_30d.toLocaleString()}
          sub="before the batch date" />
        <Tile icon={ClipboardList} label="Admissions on record" value={data.admissions_on_record.toLocaleString()}
          sub="every scored admission of these patients" />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-ns-navy">Risk bands</h2>
          <p className="text-xs text-gray-500">Current readmission risk, latest batch</p>
          <div className="mt-4 flex h-3 overflow-hidden rounded-full bg-gray-100">
            <div className="bg-risk-high" style={{ width: `${pct(bands.High)}%` }} />
            <div className="bg-risk-medium" style={{ width: `${pct(bands.Medium)}%` }} />
            <div className="bg-risk-low" style={{ width: `${pct(bands.Low)}%` }} />
          </div>
          <ul className="mt-4 space-y-2 text-sm">
            {[['High', 'bg-risk-high'], ['Medium', 'bg-risk-medium'], ['Low', 'bg-risk-low']].map(([b, c]) => (
              <li key={b}>
                <Link to={`/patients?filter=${b}`} className="flex items-center justify-between rounded-md px-2 py-1.5 hover:bg-gray-50">
                  <span className="flex items-center gap-2 text-gray-700"><span className={`h-3 w-3 rounded-full ${c}`} />{b}</span>
                  <span className="font-semibold text-gray-900">{bands[b].toLocaleString()} <span className="font-normal text-gray-500">· {pct(bands[b])}%</span></span>
                </Link>
              </li>
            ))}
          </ul>
        </section>

        <HighRiskTrend />
      </div>

    </div>
  );
}