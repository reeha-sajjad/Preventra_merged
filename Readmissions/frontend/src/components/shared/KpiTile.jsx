import React from 'react';
import { Link } from 'react-router-dom';

/**
 * A summary number, drawn exactly as GLP-1's KPICard
 * (GLP1/Frontend/src/components/shared/index.jsx): a white card, the label in
 * small capitals, a coloured icon chip, the number in the display face.
 *
 * Replaces the per-page Tile components. It accepts all of their props:
 *   tone     'gray' | 'blue' | 'red' | 'amber' | 'green', or one of the text
 *            classes the old tiles used ('text-risk-high', 'text-amber-700', ...)
 *   to       makes the tile a link
 *   onClick  makes it a filter button; `active` marks the chosen one
 */
const COLORS = {
  blue: '#1B4F8A',   // --p-info, GLP-1's primary
  red: '#C62828',
  amber: '#EF6C00',
  green: '#2E7D32',
};

function colorOf(tone) {
  if (!tone || tone === 'gray' || tone === 'blue' || /ns-navy|gray-9|gray-8/.test(tone)) return COLORS.blue;
  if (COLORS[tone]) return COLORS[tone];
  if (/risk-high|red/.test(tone)) return COLORS.red;
  if (/risk-medium|amber|yellow|orange/.test(tone)) return COLORS.amber;
  if (/risk-low|green/.test(tone)) return COLORS.green;
  return COLORS.blue;
}

export default function KpiTile({ icon: Icon, label, value, sub, tone, to, active, onClick }) {
  const color = colorOf(tone);
  const shown = typeof value === 'number' ? value.toLocaleString() : value;
  const body = (
    <>
      <div className="flex items-start justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wider text-gray-500 leading-snug">{label}</span>
        {Icon && (
          <span className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0" style={{ background: `${color}18` }}>
            <Icon size={15} style={{ color }} />
          </span>
        )}
      </div>
      <div>
        <div className="font-display text-2xl font-semibold leading-none text-gray-800">{shown}</div>
        {sub && <div className="text-xs text-gray-500 mt-1.5">{sub}</div>}
      </div>
    </>
  );
  const base = 'card p-5 flex flex-col gap-3 text-left animate-fade-up min-w-0';
  const ring = active ? { boxShadow: `0 0 0 2px ${color}`, borderColor: color } : undefined;
  if (onClick) {
    return (
      <button type="button" onClick={onClick} aria-pressed={!!active} className={`${base} card-hover w-full`} style={ring}>
        {body}
      </button>
    );
  }
  if (to) return <Link to={to} className={`${base} card-hover block`}>{body}</Link>;
  return <div className={base}>{body}</div>;
}
