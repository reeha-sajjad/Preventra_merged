import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer, Cell,
} from 'recharts';
import { ChartTooltip } from '../shared';
import { SEGMENT_SHORT } from '../../data/mockData';

const DRIVER_COLORS = {
  ESRD:             '#C62828',
  CV_event:         '#EF6C00',
  Uncontrolled_T2D: '#1E88E5',
  Baseline:         '#A0AEC0',
};

const DRIVER_LABEL = {
  ESRD:             'ESRD / Dialysis',
  CV_event:         'CV Event',
  Uncontrolled_T2D: 'Uncontrolled T2D',
  Baseline:         'Baseline care (controlled)',
};

const fmtMoney = (n) => {
  if (!Number.isFinite(n)) return '—';
  if (Math.abs(n) >= 1e6) return `$${(n / 1e6).toFixed(2)}M`;
  if (Math.abs(n) >= 1e3) return `$${(n / 1e3).toFixed(1)}K`;
  return `$${Math.round(n)}`;
};

/**
 * Stacked bar: one bar per cluster, stacked by cost driver.
 *
 * Props:
 *   data: [{cluster_id, cluster_label, cost_by_driver_5yr: {ESRD, CV_event, Uncontrolled_T2D}}]
 *   height: chart height in px (default 300)
 */
export default function CostDriverStackedBar({ data, height = 300 }) {
  // The card total also includes the yearly cost of the "controlled" state, which the driver split leaves
  // out. Show it as a grey base so each bar adds up to the per-patient figure on the cluster card.
  const chartData = (data ?? []).map(c => {
    const ESRD = c.cost_by_driver_5yr?.ESRD ?? 0;
    const CV_event = c.cost_by_driver_5yr?.CV_event ?? 0;
    const Uncontrolled_T2D = c.cost_by_driver_5yr?.Uncontrolled_T2D ?? 0;
    const total = c.avg_downstream_cost_5yr ?? 0;
    return {
      name: SEGMENT_SHORT[c.cluster_id] ?? `Cluster ${c.cluster_id}`,
      Baseline: Math.max(0, total - ESRD - CV_event - Uncontrolled_T2D),
      ESRD, CV_event, Uncontrolled_T2D,
    };
  });

  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={chartData} margin={{ top: 10, right: 20, bottom: 8, left: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#EDF2F7" />
        <XAxis dataKey="name" tick={{ fontSize: 11 }} />
        <YAxis tickFormatter={fmtMoney} tick={{ fontSize: 11 }} />
        <Tooltip content={<ChartTooltip formatter={(v, name) => [fmtMoney(v), DRIVER_LABEL[name] ?? name]} />} />
        <Legend
          formatter={(v) => <span style={{ fontSize: 11, color: '#4A5568' }}>{DRIVER_LABEL[v] ?? v}</span>}
          iconType="circle"
          iconSize={8}
          wrapperStyle={{ paddingTop: 8 }}
        />
        <Bar dataKey="Baseline"         stackId="a" fill={DRIVER_COLORS.Baseline} />
        <Bar dataKey="Uncontrolled_T2D" stackId="a" fill={DRIVER_COLORS.Uncontrolled_T2D} />
        <Bar dataKey="CV_event"         stackId="a" fill={DRIVER_COLORS.CV_event} />
        <Bar dataKey="ESRD"             stackId="a" fill={DRIVER_COLORS.ESRD} />
      </BarChart>
    </ResponsiveContainer>
  );
}
