import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  MANUAL_ENTRY_ENABLED, getManualEntrySchema, getManualTemplate, scoreManualRecords, parseManualFile,
  addManualRecords, lookupManualPatient, getPatientSummary, isReasonRequired,
} from '../api';
import { can, ADD_PATIENT_ROLES } from '../roles';
import RiskBadge from '../components/shared/RiskBadge';
import InsurerPicker from '../components/insurance/InsurerPicker';
import PharmacySelect from '../components/pharmacy/PharmacySelect';
import DriverCard from '../components/shared/DriverCard';
import ClinicalGate from '../components/shared/ClinicalGate';
import {
  MimicPatientForm, IdentityFields, emptyForm, emptyIdentity, identityPayload, filledFieldCount,
  ALL_FIELD_KEYS, CATEGORICAL_FIELDS, ENCOUNTER_FLAGS, MEDICATION_FLAGS, COMORBIDITIES,
} from '../components/shared/PatientFormFields';
import {
  UserPlus, Loader2, AlertCircle, CheckCircle, Info, Download, Upload, ArrowRight,
} from 'lucide-react';

// A blank is unknown, not zero (see PatientFormFields): only supplied fields are sent.
const supplied = (form) => Object.fromEntries(
  Object.entries(form).filter(([, v]) => v !== null && v !== undefined && v !== ''));

// What a record still needs before it can be ADDED to the list. The server
// checks the same (api/manual_patients.add_errors); this only explains it.
const missingForAdd = (record) => [
  ...(record.discharge_date ? [] : ['a discharge date']),
  ...(record.primary_icd_code || record.primary_diagnosis ? [] : ['a diagnosis']),
];

// A patient id typed as the reference. The dataset's ids are upper case; a hospital's own ids
// are left exactly as typed.
const normaliseId = (value) => {
  const text = String(value ?? '').trim();
  return /^(pt|mimic|man)-/i.test(text) ? text.toUpperCase() : text;
};

// A blank form: every model field unknown. The discharge date lives in the identity section.
const blankForm = () => { const f = emptyForm(); delete f.discharge_date; return f; };

const COMORBIDITY_KEYS = new Set(COMORBIDITIES.map((c) => c.key));
const CATEGORICAL_KEYS = new Set(CATEGORICAL_FIELDS.map((c) => c.key));
const FLAG_KEYS = new Set([...ENCOUNTER_FLAGS, ...MEDICATION_FLAGS].map((c) => c.key)
  .concat(['disch_home', 'disch_snf', 'disch_ama']));

// The form as a patient's held inputs fill it. A comorbidity the patient does not have stays
// unticked (the box has no "no"), a flag becomes the 1 / 0 the Yes / No toggle reads, and
// anything not held stays unknown.
const formFromLookup = (inputs) => {
  const form = blankForm();
  ALL_FIELD_KEYS.forEach((key) => {
    const v = inputs?.[key];
    if (v === null || v === undefined || v === '') return;
    if (COMORBIDITY_KEYS.has(key)) form[key] = v ? true : null;
    else if (FLAG_KEYS.has(key)) form[key] = v === true ? 1 : v === false ? 0 : Number(v);
    else if (CATEGORICAL_KEYS.has(key)) form[key] = String(v);
    else if (Number.isFinite(Number(v))) form[key] = Number(v);
  });
  return form;
};

const DATE_TEXT = /^\d{4}-\d{2}-\d{2}$/;
const numberOrNull = (v) => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));

const identityFromLookup = (data) => {
  const id = data.identity || {};
  const secondary = (id.secondary_diagnoses || []).filter(Boolean);
  return {
    ...emptyIdentity(),
    external_ref: String(data.patient_id),
    admit_date: DATE_TEXT.test(id.admit_date || '') ? id.admit_date : null,
    discharge_date: DATE_TEXT.test(id.discharge_date || '') ? id.discharge_date : null,
    primary_icd_code: id.primary_icd_code || null,
    primary_diagnosis: id.primary_diagnosis || null,
    secondary_diagnoses: secondary.length ? secondary.join('; ') : null,
    weight_kg: numberOrNull(id.weight_kg),
    spo2: numberOrNull(id.spo2),
    sbp: numberOrNull(id.sbp),
    heart_rate: numberOrNull(id.heart_rate),
  };
};

// What a form says, as one comparable text: only the fields it holds, in a fixed order.
// The reference is left out: retyping it in another case is not a change to the patient.
const recordKey = (record) => JSON.stringify(
  Object.entries(record).filter(([k]) => k !== 'external_ref').sort(([a], [b]) => (a < b ? -1 : 1)));

const csvCell = (value) => {
  const text = String(value ?? '');
  return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
};

function AddNote() {
  return (
    <p className="text-sm text-gray-600">
      {can(ADD_PATIENT_ROLES)
        ? 'Adding patients to the list is switched off on this deployment. You can still calculate scores.'
        : 'Only hospital admins can add patients to the list. You can still calculate scores.'}
    </p>
  );
}

function Tab({ active, onClick, children }) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      onClick={onClick}
      className={`px-4 py-2 text-sm font-semibold border-b-2 -mb-px transition-colors ${
        active ? 'border-ns-navy text-ns-navy' : 'border-transparent text-gray-600 hover:text-gray-900'}`}
    >
      {children}
    </button>
  );
}

function ErrorBox({ title, children }) {
  return (
    <div className="bg-red-50 border border-red-200 rounded-xl p-4 flex items-start space-x-3 text-red-800">
      <AlertCircle size={20} className="mt-0.5 shrink-0" />
      <div>
        <div className="font-semibold">{title}</div>
        <div className="text-sm mt-0.5 text-red-700">{children}</div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Type the details in
// ---------------------------------------------------------------------------
function TypedPatient({ categoricals, canAdd }) {
  const [form, setForm] = useState(blankForm);
  const [identity, setIdentity] = useState(emptyIdentity);
  const [calculating, setCalculating] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);       // the scored row, and the record it scored
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState(null);
  const [added, setAdded] = useState(null);

  // The patient the reference names, when it is one on the caller's list.
  // { status: loading | found | missing | reason | dismissed | error, id, data?, reasons?, message? }
  const [lookup, setLookup] = useState(null);
  const lookupSeq = useRef(0);                   // a slower, older answer must not overwrite a newer one
  const inFlight = useRef(null);                 // the lookup being waited for, so Calculate can wait too

  const ref = normaliseId(identity.external_ref);
  const onList = lookup && ['found', 'reason', 'dismissed'].includes(lookup.status) && ref === lookup.id
    ? lookup.id : null;
  const linked = onList && lookup.status === 'found' ? lookup.data : null;

  const set = (key) => (val) => setForm((f) => ({ ...f, [key]: val }));
  const setId = (key) => (val) => {
    setIdentity((f) => ({ ...f, [key]: val }));
    // Another reference drops a lookup that is not filled yet; a filled form stays as a template.
    if (key === 'external_ref' && lookup && lookup.status !== 'found' && normaliseId(val) !== lookup.id) {
      if (lookup.status === 'loading') lookupSeq.current += 1;
      setLookup(null);
    }
  };

  // One lookup at a time matters: the answer that fills the form is the newest one asked for.
  // Returns how it ended: found | reason | missing | error | superseded.
  const fetchLookup = async (id, seq) => {
    try {
      const data = await lookupManualPatient(id);
      if (seq !== lookupSeq.current) return 'superseded';
      const filled = { form: formFromLookup(data.inputs), identity: identityFromLookup(data) };
      setForm(filled.form);
      setIdentity(filled.identity);
      setResult(null);
      setError(null);
      setAdded(null);
      setAddError(null);
      setLookup({ status: 'found', id: String(data.patient_id), data, filled });
      return 'found';
    } catch (err) {
      if (seq !== lookupSeq.current) return 'superseded';
      if (isReasonRequired(err)) {
        // The prompt is for the patient as stored (an old MIMIC- id is a PT- id now).
        const stored = err.patientId || id;
        try {
          const summary = await getPatientSummary(stored);
          if (seq !== lookupSeq.current) return 'superseded';
          if (summary.detail_access !== 'reason_required') {
            setLookup({ status: 'error', id, message: 'The patient list could not be checked.' });
            return 'error';
          }
          if (stored !== id) setIdentity((f) => ({ ...f, external_ref: stored }));
          setLookup({ status: 'reason', id: stored, reasons: summary.reasons || [] });
          return 'reason';
        } catch (summaryErr) {
          if (seq !== lookupSeq.current) return 'superseded';
          setLookup({ status: 'error', id, message: summaryErr.message || 'The patient list could not be checked.' });
          return 'error';
        }
      }
      if (err.status === 404) {
        setLookup({ status: 'missing', id });
        return 'missing';
      }
      setLookup({ status: 'error', id, message: err.message || 'The patient list could not be checked.' });
      return 'error';
    }
  };

  const runLookup = (value, force) => {
    const id = normaliseId(value);
    if (!id) {
      lookupSeq.current += 1;
      setLookup(null);
      return Promise.resolve('none');
    }
    if (!force && lookup?.id === id && lookup.status !== 'error') return Promise.resolve('none');   // blur after Enter
    lookupSeq.current += 1;
    const seq = lookupSeq.current;
    setLookup({ status: 'loading', id });
    const work = fetchLookup(id, seq);
    inFlight.current = work;
    work.finally(() => { if (inFlight.current === work) inFlight.current = null; });
    return work;
  };

  // Who pays (api/patient_insurer.py): only sent when the patient can be added.
  const [payer, setPayer] = useState({ insurer: '', member_id: '' });
  const [pharmacyId, setPharmacyId] = useState('');
  const payerPayload = () => (canAdd && payer.insurer
    ? { insurer: payer.insurer, ...(payer.member_id.trim() ? { insurer_member_id: payer.member_id.trim() } : {}) }
    : {});

  // A patient already on the list is not added, so who pays for them is not sent.
  const record = () => ({ ...supplied(form), ...identityPayload(identity),
                          ...(onList ? {} : { ...payerPayload(), ...(canAdd && pharmacyId ? { pharmacy: pharmacyId } : {}) }) });

  const calculate = async (e) => {
    e.preventDefault();
    setCalculating(true);
    setError(null);
    setResult(null);
    setAdded(null);
    setAddError(null);
    try {
      // Pressing Calculate leaves the reference box, which starts a lookup. Wait for it: a
      // filled form (or a reason to give) is for the person to look at first, not to score.
      let outcome = null;
      while (inFlight.current) outcome = await inFlight.current;
      if (outcome === 'found' || outcome === 'reason') return;
      const sent = record();
      const res = await scoreManualRecords([sent], linked ? lookup.id : undefined);
      const row = res.rows[0];
      if (row.errors?.length) setError(row.errors.join('; '));
      else {
        const asFilled = linked && lookup.filled
          && recordKey({ ...supplied(lookup.filled.form), ...identityPayload(lookup.filled.identity) })
            === recordKey(sent);
        setResult({ ...row, sent, onList,
          linked: linked ? { id: lookup.id, basis: linked.basis, list: linked.list, changed: !asFilled } : null });
      }
    } catch (err) {
      setError(err.message || 'The score could not be calculated.');
    } finally {
      setCalculating(false);
    }
  };

  const add = async () => {
    setAdding(true);
    setAddError(null);
    try {
      const res = await addManualRecords([result.sent]);
      setAdded(res.added[0]);
    } catch (err) {
      setAddError(err.message || 'The patient could not be added.');
    } finally {
      setAdding(false);
    }
  };

  const reset = () => {
    setForm(blankForm());
    setIdentity(emptyIdentity());
    setLookup(null);
    lookupSeq.current += 1;
    setPayer({ insurer: '', member_id: '' });
    setPharmacyId('');
    setResult(null);
    setError(null);
    setAdded(null);
    setAddError(null);
  };

  const missing = result ? missingForAdd(result.sent) : [];

  let status = 'Type a patient id from your list (such as PT-12345678) to fill in their details.';
  if (lookup?.status === 'loading') status = `Looking up ${lookup.id}...`;
  else if (lookup?.status === 'found' && linked) {
    status = (
      <>
        Filled from {lookup.id} on your patient list.
        {linked.reason ? ` ${linked.reason}` : ''}
        {linked.vitals === 'simulated' ? ' The discharge vitals are simulated demo values.' : ''}
        {' '}
        <button type="button" onClick={reset} className="underline text-ns-navy hover:text-blue-900">Clear form</button>
      </>
    );
  } else if (lookup?.status === 'found') {
    status = `Filled from ${lookup.id}. With a different reference this is scored as a new patient.`;
  } else if (lookup?.status === 'missing') {
    status = `${lookup.id} isn't a patient on your list, so it's kept as your reference only.`;
  } else if (lookup?.status === 'reason') {
    status = `${lookup.id} is on your list. Give a reason below to fill in their details.`;
  } else if (lookup?.status === 'dismissed') {
    status = `Not filled. ${lookup.id} is on your patient list, so it can be scored here but not added again.`;
  } else if (lookup?.status === 'error') {
    status = lookup.message;
  }

  // The reason prompt sits right under the reference box it is about (it is a form of its own, so it
  // cannot be inside the Calculate form).
  const below = lookup?.status === 'reason' ? (
    <div className="mt-3 space-y-2 max-w-3xl">
      <ClinicalGate compact patientId={lookup.id} reasons={lookup.reasons} submitLabel="Fill in their details"
        onOpened={() => runLookup(lookup.id, true)} />
      <button type="button" onClick={() => setLookup({ status: 'dismissed', id: lookup.id })}
        className="text-sm underline text-ns-navy hover:text-blue-900">
        Keep it as a reference only
      </button>
    </div>
  ) : null;

  const scoreGap = result?.linked && typeof result.linked.list?.risk_score === 'number'
    ? Math.abs(Number(result.risk_score) - result.linked.list.risk_score) : null;

  return (
    <>
      <IdentityFields identity={identity} set={setId}
        reference={{ onLookup: runLookup, busy: lookup?.status === 'loading', status, below }} />
      <form onSubmit={calculate} className="space-y-5">
        {canAdd && !onList && (
          <section className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
            <h3 className="mb-1 text-base font-semibold text-ns-navy">Insurance and pharmacy</h3>
            <p className="mb-3 text-xs text-gray-500">
              Who pays for this patient and where they fill prescriptions. Their insurer and pharmacy see them
              once they’re added. This isn’t the “Insurance” type further down, which only feeds the risk score.
            </p>
            <InsurerPicker value={payer} onChange={setPayer} idPrefix="add-payer" />
            <div className="mt-3 sm:w-1/2 sm:pr-1.5"><PharmacySelect value={pharmacyId} onChange={setPharmacyId} /></div>
          </section>
        )}
        <MimicPatientForm form={form} set={set} categoricals={categoricals} showDischargeDate={false} />

        {error && <ErrorBox title="Could not calculate">{error}</ErrorBox>}

        <div className="flex flex-wrap items-center justify-end gap-4">
          <span className="text-sm text-gray-600">
            {linked?.basis === 'stored'
              ? `Filled from ${lookup.id}. Fields this form doesn't show come from their stored record. Nothing is saved.`
              : `${filledFieldCount(form)} field${filledFieldCount(form) === 1 ? '' : 's'} supplied — the rest score as unknown. Nothing is saved.`}
          </span>
          <button
            type="submit"
            disabled={calculating}
            className="px-8 py-3 bg-ns-navy text-white rounded-xl font-semibold hover:bg-blue-900 transition-colors shadow-sm focus:ring-2 focus:ring-offset-2 focus:ring-ns-navy disabled:opacity-60 disabled:cursor-not-allowed flex items-center space-x-2"
          >
            {calculating
              ? <><Loader2 size={18} className="animate-spin" /><span>Calculating...</span></>
              : <span>Calculate risk</span>}
          </button>
        </div>
      </form>

      {result && (
        <div className="space-y-5 animate-in slide-in-from-bottom-4 fade-in duration-500">
          <div className="bg-white rounded-xl border border-gray-200 shadow-sm p-6">
            <h2 className="text-base font-semibold text-ns-navy mb-1">Risk result</h2>
            <p className="text-xs text-gray-600 mb-4">
              {result.linked
                ? `Calculated only. Nothing is saved, and ${result.linked.id}'s score on the list is unchanged.`
                : 'Calculated only. This patient is not on any list.'}
            </p>
            <div className="flex items-center justify-center space-x-10 py-2">
              <div className="flex flex-col items-center">
                <span className="text-sm text-gray-600 mb-1">Risk score</span>
                <span className="text-6xl font-black text-ns-navy">{parseFloat(result.risk_score).toFixed(1)}%</span>
              </div>
              <div className="h-16 w-px bg-gray-200" />
              <div className="flex flex-col items-center space-y-2">
                <span className="text-sm text-gray-600">Risk band</span>
                <RiskBadge riskBand={result.risk_band} size="md" />
              </div>
            </div>
            {scoreGap !== null && (
              <div className="mt-3 flex flex-wrap items-center justify-center gap-x-2 gap-y-1 text-sm text-gray-700">
                <span>On the list at discharge: {result.linked.list.risk_score.toFixed(1)}%</span>
                <RiskBadge riskBand={result.linked.list.risk_band} size="sm" />
                <span>
                  {scoreGap < 0.05
                    ? 'Same as their score on the list.'
                    : ['none', 'feed'].includes(result.linked.basis)
                      ? "Their model inputs aren't held here, so this can differ from the list."
                      : result.linked.changed
                        ? 'Differs from the list because of the values changed above.'
                        : 'Differs from their score on the list, which came from an earlier scoring.'}
                </span>
              </div>
            )}
          </div>

          <div className="bg-white rounded-xl border border-gray-200 shadow-sm p-6">
            <h3 className="text-base font-semibold text-ns-navy mb-4 border-b pb-2">Top 3 risk drivers</h3>
            <div className="space-y-3">
              {(result.drivers || []).map((d, i) => (
                <DriverCard key={i} label={d.label} value={d.value} explanation={d.explanation}
                  category={d.category} riskBand={result.risk_band} />
              ))}
            </div>
          </div>

          <div className="bg-white rounded-xl border border-gray-200 shadow-sm p-6 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
            {result.onList ? (
              <p className="text-sm text-gray-800">
                <span className="font-medium">{result.onList} is already on your patient list, so they can&apos;t be added again.</span>
                {' '}To save a new score, open them and use Re-evaluate or Update patient.
              </p>
            ) : (
            <div>
              <p className="font-medium text-gray-800">Add this patient to the patient list?</p>
              {!canAdd && <AddNote />}
              {canAdd && missing.length > 0 && (
                <p className="text-sm text-gray-600 mt-0.5">
                  To add them, fill in {missing.join(' and ')} above and calculate again.
                </p>
              )}
              {canAdd && missing.length === 0 && !added && (
                <p className="text-sm text-gray-600 mt-0.5">
                  They are filed under your hospital, not yet assigned to a doctor, and scored again by the server.
                </p>
              )}
              {addError && <p className="text-sm text-red-700 mt-1">{addError}</p>}
              {added && (
                <p className="text-sm text-green-800 font-medium mt-1 flex items-center gap-1">
                  <CheckCircle size={14} /> Added as {added.patient_id}.
                </p>
              )}
            </div>
            )}
            <div className="flex items-center space-x-3">
              <button type="button" onClick={reset}
                className="px-4 py-2 text-sm font-medium border border-gray-300 rounded-lg text-gray-700 hover:bg-gray-50 transition-colors">
                New patient
              </button>
              {result.onList && (
                <Link to={`/patients/${encodeURIComponent(result.onList)}`}
                  className="group px-5 py-2 bg-ns-navy text-white rounded-lg text-sm font-semibold hover:bg-blue-900 transition-colors flex items-center space-x-2">
                  <span>Open patient</span>
                  <ArrowRight size={16} className="group-hover:translate-x-0.5 transition-transform" />
                </Link>
              )}
              {!result.onList && canAdd && (added ? (
                <Link to={`/patients/${encodeURIComponent(added.patient_id)}`}
                  className="group px-5 py-2 bg-ns-navy text-white rounded-lg text-sm font-semibold hover:bg-blue-900 transition-colors flex items-center space-x-2">
                  <span>Open patient</span>
                  <ArrowRight size={16} className="group-hover:translate-x-0.5 transition-transform" />
                </Link>
              ) : (
                <button type="button" onClick={add} disabled={adding || missing.length > 0}
                  title={missing.length ? `Needs ${missing.join(' and ')}` : undefined}
                  className="px-5 py-2 bg-ns-navy text-white rounded-lg text-sm font-semibold hover:bg-blue-900 transition-colors flex items-center space-x-2 disabled:opacity-60 disabled:cursor-not-allowed">
                  {adding
                    ? <><Loader2 size={16} className="animate-spin" /><span>Adding...</span></>
                    : <span>Add to patient list</span>}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------
// Upload a CSV
// ---------------------------------------------------------------------------
function UploadedPatients({ canAdd }) {
  const [parsed, setParsed] = useState(null);       // { rows, unknown_columns }
  const [fileName, setFileName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState(null);
  const [added, setAdded] = useState(null);

  const downloadTemplate = async () => {
    setError(null);
    try {
      const t = await getManualTemplate();
      const names = t.columns.map((c) => c.name);
      const text = [names.map(csvCell).join(','), names.map((n) => csvCell(t.example?.[n])).join(',')].join('\n');
      const url = URL.createObjectURL(new Blob([text], { type: 'text/csv' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'patients-template.csv';
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || 'The template could not be downloaded.');
    }
  };

  const choose = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setBusy(true);
    setError(null);
    setParsed(null);
    setAdded(null);
    setAddError(null);
    setFileName(file.name);
    try {
      setParsed(await parseManualFile(file));
    } catch (err) {
      setError(err.message || 'The file could not be read.');
    } finally {
      setBusy(false);
    }
  };

  const rows = parsed?.rows || [];
  const bad = rows.filter((r) => r.errors.length);
  const incomplete = rows.filter((r) => !r.errors.length && missingForAdd(r.record).length);

  const add = async () => {
    setAdding(true);
    setAddError(null);
    try {
      setAdded((await addManualRecords(rows.map((r) => r.record))).added);
    } catch (err) {
      setAddError(err.message || 'The patients could not be added.');
    } finally {
      setAdding(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="bg-white rounded-xl border border-gray-200 shadow-sm p-6 space-y-4">
        <p className="text-sm text-gray-700">
          Upload a CSV with one patient per row (1 to 500 rows). Each row is checked and scored; nothing is saved
          until you choose to add them.
        </p>
        <div className="flex flex-wrap gap-3">
          <button type="button" onClick={downloadTemplate}
            className="px-4 py-2 text-sm font-semibold border border-gray-300 rounded-lg text-gray-800 hover:bg-gray-50 flex items-center space-x-2">
            <Download size={16} /><span>Download template</span>
          </button>
          <label className="px-4 py-2 text-sm font-semibold bg-ns-navy text-white rounded-lg hover:bg-blue-900 cursor-pointer flex items-center space-x-2">
            <Upload size={16} /><span>{busy ? 'Reading...' : 'Choose a CSV file'}</span>
            <input type="file" accept=".csv,text/csv" onChange={choose} disabled={busy} className="sr-only" />
          </label>
        </div>
      </div>

      {error && <ErrorBox title="Could not use that file">{error}</ErrorBox>}

      {parsed && (
        <div className="bg-white rounded-xl border border-gray-200 shadow-sm p-6 space-y-4">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-base font-semibold text-ns-navy">{fileName}</h2>
            <span className="text-sm text-gray-600">
              {rows.length} patient{rows.length === 1 ? '' : 's'} · {bad.length} with problems
            </span>
          </div>
          {parsed.unknown_columns?.length > 0 && (
            <p className="text-sm text-gray-700 flex items-start gap-1.5">
              <Info size={15} className="mt-0.5 shrink-0" />
              <span>Ignored columns the model does not read: {parsed.unknown_columns.join(', ')}.</span>
            </p>
          )}
          <div className="overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead>
                <tr className="border-b border-gray-200 text-gray-600">
                  <th className="py-2 pr-4 font-semibold">Row</th>
                  <th className="py-2 pr-4 font-semibold">Reference</th>
                  <th className="py-2 pr-4 font-semibold">Risk score</th>
                  <th className="py-2 pr-4 font-semibold">Band</th>
                  <th className="py-2 font-semibold">Problems</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.row} className="border-b border-gray-100 align-top">
                    <td className="py-2 pr-4">{r.row}</td>
                    <td className="py-2 pr-4">{r.record.external_ref || '—'}</td>
                    <td className="py-2 pr-4 font-semibold text-gray-800">
                      {r.errors.length ? '—' : `${Number(r.risk_score).toFixed(1)}%`}
                    </td>
                    <td className="py-2 pr-4">{r.errors.length ? '—' : <RiskBadge riskBand={r.risk_band} size="sm" />}</td>
                    <td className="py-2 text-red-700">
                      {r.errors.join('; ')}
                      {!r.errors.length && missingForAdd(r.record).length > 0 && (
                        <span className="text-gray-600">Needs {missingForAdd(r.record).join(' and ')} to be added</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="border-t border-gray-100 pt-4">
            {!canAdd && <AddNote />}
            {canAdd && (
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="text-sm text-gray-700">
                  {bad.length > 0 && <p>Fix the rows with problems and upload again. Patients are added all together or not at all.</p>}
                  {bad.length === 0 && incomplete.length > 0 && (
                    <p>{incomplete.length} row{incomplete.length === 1 ? ' needs' : 's need'} a discharge date and a diagnosis before the patients can be added.</p>
                  )}
                  {addError && <p className="text-red-700">{addError}</p>}
                  {added && (
                    <p className="text-green-800 font-medium flex items-center gap-1">
                      <CheckCircle size={14} /> Added {added.length} patient{added.length === 1 ? '' : 's'}.
                      {added.length === 1 && (
                        <Link to={`/patients/${encodeURIComponent(added[0].patient_id)}`} className="underline ml-1">Open</Link>
                      )}
                    </p>
                  )}
                </div>
                {!added && (
                  <button type="button" onClick={add} disabled={adding || bad.length > 0 || incomplete.length > 0}
                    className="px-5 py-2 bg-ns-navy text-white rounded-lg text-sm font-semibold hover:bg-blue-900 transition-colors flex items-center space-x-2 disabled:opacity-60 disabled:cursor-not-allowed">
                    {adding
                      ? <><Loader2 size={16} className="animate-spin" /><span>Adding...</span></>
                      : <span>Add {rows.length} patient{rows.length === 1 ? '' : 's'} to the list</span>}
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------
export default function ManualEntry() {
  const [tab, setTab] = useState('type');
  const [categoricals, setCategoricals] = useState(null);

  // Category options are read from the model's own feature spec. If the call
  // fails the form still renders from the values baked in at build time.
  useEffect(() => {
    let cancelled = false;
    getManualEntrySchema()
      .then((schema) => { if (!cancelled && schema?.categorical) setCategoricals(schema.categorical); })
      .catch(() => { /* fall back to built-in category lists */ });
    return () => { cancelled = true; };
  }, []);

  // Calculating is open to every role that sees this page; adding is for admins
  // and only where the deployment allows it. The server refuses both anyway.
  const canAdd = MANUAL_ENTRY_ENABLED && can(ADD_PATIENT_ROLES);

  return (
    <div className="p-4 sm:p-6 max-w-5xl mx-auto space-y-6 pb-16 animate-in fade-in duration-500">
      <div className="border-b border-gray-200 pb-4">
        <div className="flex items-center space-x-3">
          <UserPlus className="text-ns-navy" size={28} />
          <div>
            <h1 className="text-xl font-semibold text-ns-navy">Score a patient</h1>
            <p className="text-gray-600 mt-0.5 text-sm">
              Get a readmission risk score for a patient who is not on your list, by typing their details or
              uploading a file. Calculating saves nothing.
            </p>
          </div>
        </div>
      </div>

      <div className="flex border-b border-gray-200" role="tablist">
        <Tab active={tab === 'type'} onClick={() => setTab('type')}>Type details</Tab>
        <Tab active={tab === 'upload'} onClick={() => setTab('upload')}>Upload a CSV</Tab>
      </div>

      {tab === 'type'
        ? <TypedPatient categoricals={categoricals} canAdd={canAdd} />
        : <UploadedPatients canAdd={canAdd} />}
    </div>
  );
}
