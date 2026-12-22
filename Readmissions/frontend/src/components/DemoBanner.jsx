import React from 'react';
import { Info } from 'lucide-react';
import { can, SOURCE_ROLES } from '../roles';

/**
 * Says plainly that what is on screen is demonstration data, so nobody reads a
 * dataset patient as a real person or a default cost as a real bill.
 *
 * On unless the build sets VITE_DEMO_DATA=false - the deployment that loads a
 * real hospital's records turns it off; forgetting to set it errs on the side
 * of saying "demo". Read at build time, like every VITE_ setting. Shown to the
 * superadmin only (SOURCE_ROLES in roles.js).
 */
export const DEMO_DATA = import.meta.env.VITE_DEMO_DATA !== 'false';

export default function DemoBanner() {
  if (!DEMO_DATA || !can(SOURCE_ROLES)) return null;
  return (
    <div role="note"
      className="flex items-start gap-2 border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-900 sm:px-6">
      <Info size={14} className="mt-0.5 shrink-0" />
      <span>
        <strong>Demo data.</strong> Patients come from a de-identified research dataset of real hospital stays, and some
        dates are moved for the demo. Cost figures are published US averages, not any hospital&rsquo;s or
        insurer&rsquo;s real figures.
      </span>
    </div>
  );
}

/**
 * The source line under every readmission cost figure. `cost` is the figure the
 * server used; `source` is the server's readmission_cost_source when the figure
 * was priced by the patient's diagnosis (the insurer home passes none).
 */
export function CostSourceNote({ className = '', cost, source = null }) {
  const priced = source && !source.national;
  const url = source?.url || 'https://hcup-us.ahrq.gov/reports/statbriefs/sb304-readmissions-2016-2020.jsp';
  const usd = (n) => `$${Math.round(n).toLocaleString('en-US')}`;
  const figure = cost ? `${usd(cost)} is` : 'The readmission cost is';
  const link = (
    <a href={url} target="_blank" rel="noopener noreferrer" className="text-ns-navy underline">
      AHRQ HCUP Statistical Brief #304
    </a>
  );
  return (
    <p className={`text-xs text-gray-500 ${className}`}>
      Illustrative figures, not this organization&rsquo;s costs.{' '}
      {priced ? (
        <>
          {figure} the mean hospital cost of a 30-day all-cause readmission after a stay in the{' '}
          &ldquo;{source.label}&rdquo; body system, all payers, in 2020 ({link}, Figure 2).
        </>
      ) : (
        <>
          {figure} the mean hospital cost of a 30-day all-cause readmission in 2020, all payers,
          patients aged 1 and older ({link})
          {source?.national ? ' - the national average, used when a principal diagnosis has no body-system figure' : ''}
          ; the line items split it for illustration.
        </>
      )}{' '}
      &ldquo;Avoidable&rdquo; assumes follow-up prevents a quarter of readmissions - an assumption, not a
      measured result.
    </p>
  );
}