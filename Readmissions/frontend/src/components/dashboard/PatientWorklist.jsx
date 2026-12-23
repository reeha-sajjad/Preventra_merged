import React, { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { getPatients, getPatientGroups, recordDownload } from '../../api';
import ConditionFilter from './ConditionFilter';
import ColumnSettings from './ColumnSettings';
import RiskBadge from '../shared/RiskBadge';
import TrendStatusBadge from '../shared/TrendStatusBadge';
import CareTeamDialog from '../shared/CareTeamDialog';
import CopyableId from '../shared/CopyableId';
import { can, ASSIGN_ROLES, INSURER_ROLES } from '../../roles';
import { ChevronRight, ChevronLeft, AlertCircle, ArrowUp, ArrowDown, ArrowDownUp,
         Download, Users } from 'lucide-react';

// ---------------------------------------------------------------------------
// CSV export
// ---------------------------------------------------------------------------
const CSV_COLUMNS = [
  { key: 'id', label: 'Patient ID' },
  { key: 'discharge_score', label: 'Discharge Score' },
  { key: 'current_score', label: 'Current Score' },
  { key: 'trend_delta', label: 'Change Since Discharge' },
  { key: 'monitoring_status', label: 'Trend Status' },
  { key: 'risk_band', label: 'Risk Band' },
  { key: 'primary_diagnosis', label: 'Admitting Diagnosis' },
  // The export is what gets opened in Excel and worked through, so it carries
  // the diagnoses the table folds away and every condition the patient has -
  // not just the one group they are monitored under.
  { key: 'other_diagnoses', label: 'Other Diagnoses',
    get: (r) => (r.diagnoses || []).slice(1).map((d) => d.title).join('; ') },
  { key: 'n_diagnoses_coded', label: 'Diagnoses Coded This Stay' },
  { key: 'conditions', label: 'Conditions Present',
    get: (r) => (r.conditions || []).map((c) => c.label).join('; ') },
  { key: 'group_label', label: 'Monitoring Group' },
  { key: 'primary_driver_label', label: 'Primary Driver' },
  { key: 'discharge_date', label: 'Discharge Date' },
  { key: 'doctor', label: 'Doctor', get: (r) => r.doctor?.name || '' },
  { key: 'nurses', label: 'Hospital nurses', get: (r) => (r.nurses || []).map((n) => n.name).join('; ') },
  { key: 'insurer', label: 'Insurer', get: (r) => r.insurer?.name || '' },
];
// An insurer's export: the hospital and member ID instead of the care team -
// the server sends no doctors or nurses to an insurer (api/hospital.for_insurer).
const INSURER_CSV_KEYS = new Set(['doctor', 'nurses', 'insurer']);
const INSURER_CSV_EXTRA = [
  { key: 'member_id', label: 'Member ID', get: (r) => r.member_id || '' },
  { key: 'hospital', label: 'Hospital', get: (r) => r.hospital || '' },
];
// Left out of a hospital admin's or insurer's export, as the server leaves them
// out of their rows: the clinical layer opens one patient at a time.
const CLINICAL_CSV_KEYS = new Set(['primary_diagnosis', 'other_diagnoses', 'n_diagnoses_coded',
  'conditions', 'group_label', 'primary_driver_label']);

function escapeCsvField(value) {
  const str = String(value ?? '');
  if (/[",\n]/.test(str)) return `"${str.replace(/"/g, '""')}"`;
  return str;
}

function downloadWorklistCsv(rows, redacted) {
  const insurer = can(INSURER_ROLES);
  const columns = [...CSV_COLUMNS.filter((c) => (!redacted || !CLINICAL_CSV_KEYS.has(c.key))
                                         && !(insurer && INSURER_CSV_KEYS.has(c.key))),
                   ...(insurer ? INSURER_CSV_EXTRA : [])];
  const header = columns.map((c) => c.label).join(',');
  const lines = rows.map((row) =>
    columns.map((c) => escapeCsvField(c.get ? c.get(row) : row[c.key])).join(','));
  const csv = [header, ...lines].join('\n');

  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `patient_worklist_${new Date().toISOString().split('T')[0]}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

// ---------------------------------------------------------------------------
// Risk bands
// ---------------------------------------------------------------------------
// Where the standard model cuts its bands, in percent. A row's band is always
// the one the API sent; these only draw the ticks and the legend.
const BAND_FLOORS = { medium: 20, high: 40 };
const BANDS = {
  high:   { label: 'High',   range: '≥40%',     fill: 'bg-risk-high',   ink: 'text-risk-high', pill: 'bg-red-50 text-risk-high' },
  medium: { label: 'Medium', range: '20–39.9%', fill: 'bg-risk-medium', ink: 'text-amber-700', pill: 'bg-amber-50 text-amber-700' },
  low:    { label: 'Low',    range: '<20%',     fill: 'bg-risk-low',    ink: 'text-risk-low',  pill: 'bg-green-50 text-risk-low' },
};
const UNKNOWN_BAND = { label: '—', fill: 'bg-gray-400', ink: 'text-gray-500', pill: 'bg-gray-100 text-gray-600' };
const bandOf = (band) => BANDS[band?.toLowerCase()] || UNKNOWN_BAND;

// A hospital's own Model Studio model can cut its bands elsewhere, and the
// response does not say where. One row that disagrees with 20/40 means those
// numbers must not be quoted.
function fitsStandardBands(rows) {
  return rows.every((r) => {
    const score = parseFloat(r.risk_score);
    const band = r.risk_band?.toLowerCase();
    if (!Number.isFinite(score) || !BANDS[band]) return true;
    if (score >= BAND_FLOORS.high) return band === 'high';
    return band === (score >= BAND_FLOORS.medium ? 'medium' : 'low');
  });
}

// ---------------------------------------------------------------------------
// Diagnoses
// ---------------------------------------------------------------------------
/**
 * Every diagnosis recorded for the admission, not only the admitting one.
 *
 * A patient averages 11.8 coded diagnoses; the Phase-1 extract keeps the
 * principal plus three secondaries, and only the principal keeps its ICD code.
 * The count of what is not shown travels with the list rather than being
 * quietly dropped, because "4 diagnoses" and "4 of 18" mean different things
 * when you are deciding whether a patient is sicker than the row suggests.
 *
 * Conditions that put the patient in a monitoring group are marked, so a row
 * admitted for liver disease and returned under a heart failure filter shows
 * on its face which line matched.
 */
function DiagnosisCell({ row, highlight }) {
  const [open, setOpen] = useState(false);
  const list = row.diagnoses?.length
    ? row.diagnoses
    : [{ position: 'principal', code: row.primary_icd_code, title: row.primary_diagnosis, group: '' }];

  const principal = list[0];
  const secondary = list.slice(1);
  // A condition the user filtered on is always worth showing; otherwise the
  // extra lines stay folded so the table keeps its shape.
  const matched = secondary.filter((d) => d.group && highlight.includes(d.group));
  const shown = open ? secondary : matched;
  const hidden = secondary.length - shown.length;
  const notCoded = Math.max((row.n_diagnoses_coded || 0) - list.length, 0);

  const Line = ({ d, bold }) => (
    <div className="flex items-baseline gap-1.5">
      <span className={`truncate ${bold ? 'text-gray-700' : 'text-gray-500'}`} title={d.title}>
        {d.title || <span className="text-gray-500">not coded</span>}
      </span>
      {d.group && highlight.includes(d.group) && (
        <span className="shrink-0 text-[10px] uppercase tracking-wide text-ns-navy bg-ns-navy/5 border border-ns-navy/15 rounded px-1 py-px">
          {d.group_label}
        </span>
      )}
    </div>
  );

  return (
    <div className="space-y-0.5">
      <Line d={principal} bold />
      {principal.code && (
        <div className="text-xs text-gray-500">ICD {principal.code}</div>
      )}

      {shown.map((d, i) => <Line key={`${d.title}-${i}`} d={d} />)}

      {(hidden > 0 || open) && secondary.length > 0 && (
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); setOpen((o) => !o); }}
          className="-my-1.5 py-1.5 text-xs text-ns-navy/70 hover:text-ns-navy hover:underline"
        >
          {open ? 'show less' : `+${hidden} more ${hidden === 1 ? 'diagnosis' : 'diagnoses'}`}
        </button>
      )}

      {open && notCoded > 0 && (
        <div className="text-[11px] text-gray-500">
          {notCoded} further {notCoded === 1 ? 'diagnosis' : 'diagnoses'} coded for this stay, not in the extract
        </div>
      )}

      {row.group_label && row.clinical_group !== 'general' && (
        <div className="text-xs text-ns-navy/70 pt-0.5" title={row.group_evidence || undefined}>
          Monitored as: {row.group_label}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Change since discharge
// ---------------------------------------------------------------------------
// `since` is the smaller form under the table's risk bar, which says what the
// change is measured from.
function DeltaCell({ delta, since = false }) {
  if (delta === null || delta === undefined) {
    return <span className="text-xs text-gray-300">—</span>;
  }
  const rounded = parseFloat(delta);
  const size = since ? 'text-xs font-medium' : 'text-sm font-bold';
  const arrow = since ? 12 : 14;
  const suffix = since ? ' since discharge' : '';
  if (rounded > 0.4) {
    return (
      <span className={`inline-flex items-center ${size} text-risk-high`}>
        <ArrowUp size={arrow} className="mr-0.5" />+{rounded.toFixed(1)}{suffix}
      </span>
    );
  }
  if (rounded < -0.4) {
    return (
      <span className={`inline-flex items-center ${size} text-risk-low`}>
        <ArrowDown size={arrow} className="mr-0.5" />{rounded.toFixed(1)}{suffix}
      </span>
    );
  }
  return (
    <span className={`${since ? 'text-xs' : 'text-sm'} font-medium text-gray-500`}>
      {since && rounded > 0 ? '+' : ''}{rounded.toFixed(1)}{suffix}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Care team
// ---------------------------------------------------------------------------
function CareTeamCell({ row }) {
  // An insurer gets the hospital, not the clinical staff.
  if (can(INSURER_ROLES)) return <div className="text-sm text-gray-700">{row.hospital || '—'}</div>;
  const nurses = row.nurses || [];
  return (
    <div className="space-y-0.5 text-sm">
      <div className={row.doctor ? 'text-gray-700' : 'text-risk-high'}>
        {row.doctor ? row.doctor.name : 'No doctor'}
      </div>
      <div className="text-xs text-gray-500">
        {nurses.length ? nurses.map((n) => n.name).join(', ') : 'No nurse'}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Skeleton
// ---------------------------------------------------------------------------
function WorklistSkeleton() {
  return (
    <div className="bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden animate-pulse">
      <div className="px-6 py-3 border-b border-gray-100 flex justify-between gap-3">
        <div className="h-8 w-48 bg-gray-100 rounded-lg" />
        <div className="h-8 w-32 bg-gray-100 rounded-lg" />
      </div>
      <div className="px-6 py-2 border-b border-gray-100">
        <div className="h-4 w-72 max-w-full bg-gray-100 rounded" />
      </div>
      <div className="bg-gray-50 border-b border-gray-200 px-6 py-4 flex justify-between gap-4">
        {['w-24','w-16','w-20','w-24','w-32','w-12'].map((w, i) => (
          <div key={i} className={`h-4 bg-gray-200 rounded ${w}`} />
        ))}
      </div>
      {[...Array(8)].map((_, i) => (
        <div key={i} className="px-6 py-3 border-b border-gray-100 flex items-center justify-between gap-4">
          <div className="space-y-2">
            <div className="h-2 w-40 bg-gray-100 rounded-full" />
            <div className="h-4 w-28 bg-gray-100 rounded" />
          </div>
          <div className="h-5 w-16 bg-gray-100 rounded" />
          <div className="h-4 w-20 bg-gray-100 rounded" />
          <div className="h-4 w-24 bg-gray-100 rounded" />
          <div className="h-4 w-32 bg-gray-100 rounded" />
          <div className="h-7 w-16 bg-gray-100 rounded-lg" />
        </div>
      ))}
    </div>
  );
}

// What the worklist's current score is made of, for the hover text: the
// discharge score, then one re-score per monitoring week.
const scoreHistory = (row) => {
  const weeks = Math.max(0, (row.weeks_tracked || 1) - 1);
  return `Latest score after ${weeks} week${weeks === 1 ? '' : 's'} of monitoring`;
};

// The current score on a 0-100 bar, with its band and how it has moved.
function RiskCell({ row, ticks }) {
  const score = parseFloat(row.risk_score);
  const known = Number.isFinite(score);
  const band = bandOf(row.risk_band);
  const monitored = row.weeks_tracked > 1 && row.discharge_score != null;
  const was = monitored ? parseFloat(row.discharge_score).toFixed(1) : '';
  return (
    <div className="w-52"
      title={monitored ? `Now · was ${was}% at discharge. ${scoreHistory(row)}` : 'At discharge'}>
      <div className="flex items-center gap-2">
        <div aria-hidden="true" className="relative h-2 flex-1 rounded-full bg-gray-200">
          <div className={`h-full rounded-full ${band.fill}`}
            style={{ width: `${known ? Math.min(Math.max(score, 0), 100) : 0}%` }} />
          {ticks && Object.values(BAND_FLOORS).map((at) => (
            <span key={at} className="absolute -inset-y-0.5 w-px bg-gray-500" style={{ left: `${at}%` }} />
          ))}
        </div>
        <span className={`w-14 text-right text-sm font-bold tabular-nums ${band.ink}`}>
          {known ? `${score.toFixed(1)}%` : '—'}
        </span>
      </div>
      <div className="mt-1 flex items-center gap-2">
        <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${band.pill}`}>{band.label}</span>
        {!monitored ? <span className="text-xs text-gray-500">At discharge</span>
          : row.trend_delta != null ? <DeltaCell delta={row.trend_delta} since />
          : <span className="text-xs text-gray-500">was {was}% at discharge</span>}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Columns
// ---------------------------------------------------------------------------
// The table's columns, in order. `clinical` ones are not sent to the roles that
// see the overview layer only.
const COLUMNS = [
  { key: 'score', label: 'Current Risk', alwaysOn: true, sortable: true },
  { key: 'trend', label: 'Trend', sortable: true },
  { key: 'id', label: 'Patient ID', alwaysOn: true, sortable: true },
  { key: 'care_team', label: 'Care Team' },
  { key: 'diagnosis', label: 'Diagnoses', sortable: true, clinical: true },
  // Not "Primary": the column now shows one of the patient's top
  // three drivers, not necessarily the highest-ranked one.
  { key: 'driver', label: 'Key Risk Driver', sortable: true, clinical: true },
  { key: 'date', label: 'Discharge Date', sortable: true },
  { key: 'insurer', label: 'Insurer' },
];
// Left off until asked for, so the default table fits a laptop screen. Without
// the clinical columns there is room for the date.
const HIDDEN_BY_DEFAULT = ['driver', 'date', 'insurer'];
const REDACTED_HIDDEN_BY_DEFAULT = ['insurer'];

function SortButton({ label, column, sort, onSort, small = false }) {
  const isSorted = sort.startsWith(`${column}-`);
  const isDesc = sort === `${column}-desc`;
  const size = small ? 12 : 14;
  return (
    <button
      type="button"
      onClick={() => onSort(column)}
      aria-label={isSorted ? `${label}, sorted ${isDesc ? 'descending' : 'ascending'}` : undefined}
      className={`group flex cursor-pointer select-none items-center gap-1.5 hover:text-gray-700 ${small ? 'text-[11px]' : ''}`}
    >
      <span aria-hidden="true" className={isSorted ? 'text-ns-navy' : 'text-gray-300 group-hover:text-gray-400'}>
        {!isSorted && <ArrowDownUp size={size} />}
        {isSorted && isDesc && <ArrowDown size={size} />}
        {isSorted && !isDesc && <ArrowUp size={size} />}
      </span>
      <span className={isSorted ? 'text-ns-navy font-semibold' : ''}>{label}</span>
    </button>
  );
}

export default function PatientWorklist({ onSelectPatient, refreshKey = 0 }) {
  const [patients, setPatients]   = useState([]);
  const [total, setTotal]         = useState(0);
  const [groups, setGroups]       = useState([]);
  const [loading, setLoading]     = useState(true);
  const [exporting, setExporting] = useState(false);
  const [error, setError]         = useState(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const [currentPage, setCurrentPage] = useState(1);
  const rowsPerPage = 25;
  // A hospital admin or insurer gets the overview layer only; the server says
  // so on the response, and the diagnosis and driver columns go.
  const [redacted, setRedacted] = useState(false);
  // Column keys picked in the Columns menu; null = the default set.
  const [chosen, setChosen] = useState(null);
  // False once any loaded row shows this model does not band at 20/40.
  const [standardBands, setStandardBands] = useState(true);
  const canAssign = can(ASSIGN_ROLES);
  const [selected, setSelected] = useState([]);
  const [assigning, setAssigning] = useState(null);       // patient ids in the dialog
  const [reloadKey, setReloadKey] = useState(0);

  // The band column is gone; a saved ?sort=band- link means the same order by score.
  const sort = (searchParams.get('sort') || 'score-desc').replace(/^band-/, 'score-');
  // The server turns these two into score-desc for redacted roles, so the
  // headers say the same.
  const headerSort = redacted && /^(diagnosis|driver)-/.test(sort) ? 'score-desc' : sort;
  // "Since Discharge" sorts from inside the Current Risk header.
  const sortedColumn = headerSort.split('-')[0].replace('delta', 'score');

  const insurer = can(INSURER_ROLES);
  const offeredColumns = COLUMNS
    .filter((c) => !(redacted && c.clinical) && !(insurer && c.key === 'insurer'))
    .map((c) => (insurer && c.key === 'care_team' ? { ...c, label: 'Hospital' } : c));
  const hiddenByDefault = redacted ? REDACTED_HIDDEN_BY_DEFAULT : HIDDEN_BY_DEFAULT;
  const picked = chosen
    ?? offeredColumns.filter((c) => !hiddenByDefault.includes(c.key)).map((c) => c.key);
  // A sorted column is always on screen, so the order is never unexplained.
  const shownColumns = offeredColumns.filter(
    (c) => c.alwaysOn || picked.includes(c.key) || c.key === sortedColumn);
  const shownKeys = shownColumns.map((c) => c.key);

  const toggleColumn = (key) => {
    const hiding = shownKeys.includes(key);
    setChosen(hiding ? shownKeys.filter((k) => k !== key) : [...shownKeys, key]);
    // ...so hiding the sorted column has to drop the sort too.
    if (hiding && key === sortedColumn) {
      const newParams = new URLSearchParams(searchParams);
      newParams.delete('sort');
      setSearchParams(newParams);
    }
  };

  const handleSort = (column) => {
    let newSort = `${column}-desc`;
    if (headerSort === `${column}-desc`) {
      newSort = `${column}-asc`;
    }
    const newParams = new URLSearchParams(searchParams);
    newParams.set('sort', newSort);
    setSearchParams(newParams);
  };

  // Every filter, the sort and the page are query parameters now.
  //
  // They used to be applied in the browser over the whole cohort, which meant
  // downloading all of it before rendering a 25-row page - 27 seconds against
  // Atlas at 2,000 patients, and worse at 4,000. MongoDB does all of it against
  // an index and returns one page, so latency no longer grows with the cohort.
  // Several conditions at once, comma separated in the URL so a filtered
  // worklist stays shareable. `match` is any (union) or all (intersection).
  const groupFilter  = (searchParams.get('group') || '')
    .split(',').map((g) => g.trim()).filter(Boolean);
  const matchMode    = searchParams.get('match') === 'all' ? 'all' : 'any';
  const bandFilter   = searchParams.get('filter') || 'All';
  const trendFilter  = searchParams.get('trend')  || 'All';
  const search       = searchParams.get('search') || '';
  // Care-team filters, from the Staff page's drill-down and the Overview.
  const care = { doctor: searchParams.get('doctor') || '', nurse: searchParams.get('nurse') || '',
                 unassigned: searchParams.get('unassigned') || '',
                 case_manager: searchParams.get('case_manager') || '' };

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setSelected([]);
    getPatients({ group: groupFilter, match: matchMode, band: bandFilter,
                  status: trendFilter, q: search, sort, ...care,
                  page: currentPage, limit: rowsPerPage })
      .then((resp) => {
        if (cancelled) return;
        setPatients(resp?.data || []);
        setTotal(resp?.total ?? 0);
        setRedacted(Boolean(resp?.redacted));
        if (!fitsStandardBands(resp?.data || [])) setStandardBands(false);
        setLoading(false);
      })
      .catch((err) => { if (!cancelled) { setError(err.message); setLoading(false); } });
    return () => { cancelled = true; };
    // groupFilter is a fresh array every render; keying the effect on its
    // joined form stops it refetching on every unrelated state change.
  }, [groupFilter.join(','), matchMode, bandFilter, trendFilter, search, sort, currentPage, // eslint-disable-line react-hooks/exhaustive-deps
      care.doctor, care.nurse, care.unassigned, care.case_manager, reloadKey, refreshKey]);

  // The conditions actually present in this batch, with counts, so the filter
  // never offers an option that would return nothing.
  useEffect(() => {
    getPatientGroups()
      .then((res) => setGroups(res?.groups || []))
      .catch(() => setGroups([]));
  }, []);

  // Back to page 1 whenever a filter or the sort changes — but only if we are
  // not already there, otherwise this fires a second, identical fetch.
  useEffect(() => {
    setCurrentPage((p) => (p === 1 ? p : 1));
  }, [groupFilter.join(','), matchMode, bandFilter, trendFilter, search, sort, // eslint-disable-line react-hooks/exhaustive-deps
      care.doctor, care.nurse, care.unassigned, care.case_manager]);

  // The server has already filtered, sorted and paged. What arrives IS the page.
  const paginatedData = patients;
  const totalPages    = Math.max(Math.ceil(total / rowsPerPage), 1);

  // Export covers the whole filtered set, not the page on screen, so it issues
  // its own request rather than serialising what happens to be rendered.
  const handleExport = async () => {
    setExporting(true);
    try {
      const resp = await getPatients({ group: groupFilter, match: matchMode,
                                       band: bandFilter, status: trendFilter,
                                       q: search, sort, ...care, page: 1, limit: 5000 });
      downloadWorklistCsv(resp?.data || [], Boolean(resp?.redacted));
      recordDownload('the patient worklist', (resp?.data || []).length).catch(() => {});
    } catch (err) {
      setError(err.message);
    } finally {
      setExporting(false);
    }
  };



  const getScoreColor = (band) => {
    const n = band?.toLowerCase();
    if (n === 'high')   return 'text-risk-high';
    if (n === 'medium') return 'text-risk-medium';
    return 'text-risk-low';
  };

  const pageIds = paginatedData.map((r) => r.id);
  const allSelected = pageIds.length > 0 && pageIds.every((id) => selected.includes(id));
  const toggleRow = (id) =>
    setSelected((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]));
  const toggleAll = () => setSelected(allSelected ? [] : pageIds);
  // The dialog offers the staff of the patients' hospital. A selection that
  // spans hospitals (only possible for the superadmin viewing every hospital)
  // is refused by the server, so the dialog gets no hospital to filter on.
  const selectionHospital = (() => {
    const hs = new Set(paginatedData.filter((r) => selected.includes(r.id)).map((r) => r.hospital_id));
    return hs.size === 1 ? [...hs][0] : undefined;
  })();

  const ariaSort = (column) => {
    if (!headerSort.startsWith(`${column}-`)) return undefined;
    return headerSort.endsWith('-desc') ? 'descending' : 'ascending';
  };

  const cellPadding = 'px-4 first:pl-6 last:pr-6';

  const renderCell = (key, row) => {
    switch (key) {
      case 'score':
        return <RiskCell row={row} ticks={standardBands} />;
      case 'trend':
        return <TrendStatusBadge status={row.monitoring_status} size="sm" short />;
      case 'id':
        return (
          <div className="font-semibold text-gray-800">
            <CopyableId id={row.id} />
            {row.member_id && <div className="text-xs font-mono font-normal text-gray-500">{row.member_id}</div>}
          </div>
        );
      case 'care_team':
        return <div className="max-w-44 whitespace-normal"><CareTeamCell row={row} /></div>;
      case 'diagnosis':
        return (
          <div className="max-w-60 whitespace-normal text-gray-700">
            <DiagnosisCell row={row} highlight={groupFilter} />
          </div>
        );
      case 'driver':
        return (
          <div className="max-w-52 truncate text-gray-600" title={row.primary_driver_label}>
            {row.primary_driver_label}
          </div>
        );
      case 'date':
        return <span className="text-gray-500">{row.discharge_date}</span>;
      case 'insurer':
        return <span className="text-gray-500">{row.insurer?.name || '—'}</span>;
      default:
        return null;
    }
  };

  if (loading) return <WorklistSkeleton />;

  if (error) {
    return (
      <div className="bg-red-50 border border-red-200 rounded-xl p-4 flex items-start space-x-3 text-red-800">
        <AlertCircle size={20} className="mt-0.5 shrink-0" />
        <div>
          <div className="font-semibold">Failed to load patient worklist</div>
          <div className="text-sm mt-0.5 text-red-600">{error}</div>
        </div>
      </div>
    );
  }

  return (
    <div className="bg-white rounded-xl border border-gray-200 shadow-sm flex flex-col">
      <div className="px-6 py-3 border-b border-gray-100 flex flex-wrap items-center justify-between gap-3">
        {/* Filter by condition. Server-side, because it has to be evaluated
            against the whole cohort rather than the rows already loaded. Not
            offered to the roles that see the overview layer only - the server
            would ignore it for them. */}
        {redacted ? (
          <p className="text-sm text-gray-500">
            Diagnoses and risk drivers open per patient, with a reason.
          </p>
        ) : (
        <ConditionFilter
          groups={groups}
          selected={groupFilter}
          match={matchMode}
          onChange={(keys, mode) => {
            const next = new URLSearchParams(searchParams);
            if (keys.length) next.set('group', keys.join(','));
            else next.delete('group');
            if (keys.length > 1 && mode === 'all') next.set('match', 'all');
            else next.delete('match');
            setSearchParams(next);
          }}
        />
        )}
        <div className="flex items-center gap-2 md:ml-auto">
        {canAssign && selected.length > 0 && (
          <button
            type="button"
            onClick={() => setAssigning(selected)}
            className="flex items-center space-x-2 px-3 py-1.5 text-sm font-semibold text-white bg-ns-navy rounded-lg hover:bg-blue-900 transition-colors"
          >
            <Users size={16} />
            <span>Assign care team ({selected.length})</span>
          </button>
        )}
        <ColumnSettings columns={offeredColumns} shown={shownKeys} onToggle={toggleColumn} />
        <button
          type="button"
          onClick={handleExport}
          disabled={total === 0 || exporting}
          className="flex items-center space-x-2 px-3 py-1.5 text-sm font-medium text-gray-600 border border-gray-300 rounded-lg hover:bg-gray-50 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          <Download size={16} />
          <span>{exporting ? 'Preparing…' : `Export CSV${total ? ` (${total.toLocaleString()})` : ''}`}</span>
        </button>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-gray-100 px-6 py-2 text-xs">
        <span className="font-semibold text-gray-600">Risk Levels:</span>
        {Object.values(BANDS).map((b) => (
          <span key={b.label} className="inline-flex items-center gap-1.5">
            <span aria-hidden="true" className={`h-2.5 w-2.5 rounded-sm ${b.fill}`} />
            <span className={`font-semibold ${b.ink}`}>{b.label}</span>
            {standardBands && <span className="text-gray-600">{b.range}</span>}
          </span>
        ))}
      </div>
      {/* Below `md` the same rows render as cards. Eight columns is 1,671px of
          table, which on a phone means swiping sideways five times to read one
          patient - technically scrollable, practically unusable. The card keeps
          the same data and the same tap target. */}
      <div className="divide-y divide-gray-100 md:hidden">
        {paginatedData.length > 0 ? (
          paginatedData.map((row) => (
            <button
              key={row.id}
              onClick={() => onSelectPatient(row.id)}
              className="block w-full px-4 py-3 text-left transition-colors active:bg-blue-50/60"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-baseline gap-2">
                    <span className={`text-2xl font-bold ${getScoreColor(row.risk_band)}`}>
                      {parseFloat(row.risk_score).toFixed(1)}%
                    </span>
                    <RiskBadge riskBand={row.risk_band} size="sm" />
                  </div>
                  <div className="mt-0.5 text-xs text-gray-500" title={scoreHistory(row)}>
                    {row.weeks_tracked > 1 && row.discharge_score != null
                      ? `Now · was ${parseFloat(row.discharge_score).toFixed(1)}% at discharge`
                      : 'At discharge'}
                  </div>
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1">
                  <TrendStatusBadge status={row.monitoring_status} size="sm" short />
                  <DeltaCell delta={row.trend_delta} />
                </div>
              </div>

              <div className="mt-2 text-sm font-semibold text-gray-800">{row.id}</div>
              {!redacted && (
                <div className="mt-1 text-sm text-gray-700">
                  <DiagnosisCell row={row} highlight={groupFilter} />
                </div>
              )}
              {row.primary_driver_label && (
                <div className="mt-1 text-xs text-gray-600">{row.primary_driver_label}</div>
              )}
              <div className="mt-2"><CareTeamCell row={row} /></div>
              <div className="mt-1 text-xs text-gray-500">
                Discharged {row.discharge_date}{row.insurer ? ` · ${row.insurer.name}` : ''}{row.member_id ? ` · ${row.member_id}` : ''}
              </div>
            </button>
          ))
        ) : (
          <div className="px-4 py-12 text-center text-gray-500">
            No patients match the current filters.
          </div>
        )}
      </div>

      <div className="hidden overflow-x-auto md:block">
        <table className="w-full text-left text-sm whitespace-nowrap">
          <thead className="bg-gray-50 border-b border-gray-200 text-gray-500 font-medium">
            <tr>
              {canAssign && (
                <th className="pl-6 pr-2 py-4 w-8">
                  <input type="checkbox" checked={allSelected} onChange={toggleAll}
                    aria-label="Select every patient on this page" className="accent-ns-navy" />
                </th>
              )}
              {shownColumns.map((c) => (
                <th key={c.key} className={`${cellPadding} py-4`}
                  aria-sort={c.sortable ? ariaSort(c.key) : undefined}>
                  {c.key === 'score' ? (
                    <div className="flex flex-col items-start gap-1">
                      <SortButton label={c.label} column="score" sort={headerSort} onSort={handleSort} />
                      <SortButton label="Since Discharge" column="delta" sort={headerSort}
                        onSort={handleSort} small />
                    </div>
                  ) : c.sortable ? (
                    <SortButton label={c.label} column={c.key} sort={headerSort} onSort={handleSort} />
                  ) : c.label}
                </th>
              ))}
              <th className={`${cellPadding} py-4`}>Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {paginatedData.length > 0 ? (
              paginatedData.map((row) => (
                <tr
                  key={row.id}
                  onClick={() => onSelectPatient(row.id)}
                  className="hover:bg-blue-50/50 cursor-pointer transition-colors group"
                >
                  {canAssign && (
                    <td className="pl-6 pr-2 py-3" onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" checked={selected.includes(row.id)}
                        onChange={() => toggleRow(row.id)} aria-label={`Select ${row.id}`}
                        className="accent-ns-navy" />
                    </td>
                  )}
                  {shownColumns.map((c) => (
                    <td key={c.key} className={`${cellPadding} py-3`}>{renderCell(c.key, row)}</td>
                  ))}
                  <td className={`${cellPadding} py-3`}>
                    <button
                      type="button"
                      onClick={(e) => { e.stopPropagation(); onSelectPatient(row.id); }}
                      aria-label={`View patient ${row.id}`}
                      className="rounded-lg bg-blue-50 px-3 py-1.5 text-xs font-semibold text-ns-navy hover:bg-blue-100"
                    >
                      View →
                    </button>
                  </td>
                </tr>
              ))
            ) : (
              <tr>
                <td colSpan={shownColumns.length + 1 + (canAssign ? 1 : 0)} className="px-6 py-12 text-center text-gray-500">
                  No patients match the current filters.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {totalPages > 0 && (
        <div className="flex flex-col items-center justify-between gap-2 rounded-b-xl border-t border-gray-200 bg-gray-50 px-4 py-3 sm:flex-row sm:px-6">
          <div className="text-sm font-medium text-gray-500">
            Showing {(currentPage - 1) * rowsPerPage + 1} to{' '}
            {Math.min(currentPage * rowsPerPage, total)} of {total.toLocaleString()} records
          </div>
          <div className="flex items-center space-x-2">
            <button
              onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
              disabled={currentPage === 1}
              aria-label="Previous page"
              className="rounded border border-gray-200 bg-white p-2 text-gray-500 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <ChevronLeft size={18} />
            </button>
            <span className="px-2 text-sm font-medium text-gray-700">
              Page {currentPage} of {totalPages}
            </span>
            <button
              onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
              disabled={currentPage === totalPages}
              aria-label="Next page"
              className="rounded border border-gray-200 bg-white p-2 text-gray-500 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <ChevronRight size={18} />
            </button>
          </div>
        </div>
      )}
      {assigning && (
        <CareTeamDialog
          patientIds={assigning}
          hospitalId={selectionHospital}
          current={assigning.length === 1 ? (() => {
            const row = paginatedData.find((r) => r.id === assigning[0]);
            return { doctorId: row?.doctor?.id || '', nurseIds: (row?.nurses || []).map((n) => n.id),
                     caseManagerId: row?.case_manager?.id || '' };
          })() : undefined}
          onClose={() => setAssigning(null)}
          onSaved={() => { setAssigning(null); setReloadKey((k) => k + 1); }}
        />
      )}
    </div>
  );
}