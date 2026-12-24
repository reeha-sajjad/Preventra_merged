import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  MANUAL_ENTRY_ENABLED, getManualEntrySchema, getManualTemplate, scoreManualRecords, parseManualFile,
  addManualRecords, lookupManualPatient, getPatientSummary, isReasonRequired, commitPatientUpdate,
} from '../api';
import { can, ADD_PATIENT_ROLES, SOURCE_ROLES, SAVE_SCORE_ROLES } from '../roles';
import RiskBadge from '../components/shared/RiskBadge';
import BulletList from '../components/shared/BulletList';
import InsurerPicker from '../components/insurance/InsurerPicker';
import PharmacySelect from '../components/pharmacy/PharmacySelect';
import ClinicalGate from '../components/shared/ClinicalGate';
import {
  MimicPatientForm, IdentityFields, emptyForm, emptyIdentity, identityPayload, RequiredContext,
  ALL_FIELD_KEYS, CATEGORICAL_FIELDS, ENCOUNTER_FLAGS, MEDICATION_FLAGS, COMORBIDITIES,
  IDENTITY_KEYS, STAY_FIELDS, UTILISATION_FIELDS, MEDICATION_COUNT_FIELDS, LAB_FIELDS,
} from '../components/shared/PatientFormFields';
import {
  Loader2, AlertCircle, CheckCircle, Info, Download, Upload,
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
const STEPS = ['Patient', 'This stay', 'History', 'Tests (optional)'];
// The form fields each of steps 1-3 shows (PatientFormFields' MimicPatientForm `step` parts).
const STEP_FIELDS = [
  null,
  ['anchor_age', ...CATEGORICAL_FIELDS.map((f) => f.key), ...STAY_FIELDS.map((f) => f.key), 'disch_home', 'disch_snf', 'disch_ama'],
  [...UTILISATION_FIELDS, ...ENCOUNTER_FLAGS, ...MEDICATION_COUNT_FIELDS, ...MEDICATION_FLAGS, ...COMORBIDITIES].map((f) => f.key),
  LAB_FIELDS.map((f) => f.key),
];
const hasValue = (v) => v !== null && v !== undefined && v !== '';

// Everything but the tests is required: a score from an empty form is the model guessing.
// Each entry: [label as the field shows it, is it filled]. Steps 0-2; step 3 (tests) is optional.
// Long-term conditions are ticks (unticked = not on their problem list), so they are never "missing".
function requiredByStep(identity, form) {
  const f = (k) => hasValue(form[k]);
  const diagnosis = hasValue(identity.primary_icd_code) || hasValue(identity.primary_diagnosis);
  return [
    [
      ['Admission date', hasValue(identity.admit_date)],
      ['Discharge date', hasValue(identity.discharge_date)],
      ['Diagnosis code', diagnosis],
      ['Diagnosis', diagnosis],
      ['Weight at discharge', hasValue(identity.weight_kg)],
      ['Oxygen saturation at discharge', hasValue(identity.spo2)],
      ['Systolic blood pressure at discharge', hasValue(identity.sbp)],
      ['Heart rate at discharge', hasValue(identity.heart_rate)],
    ],
    [
      ...STAY_FIELDS.map((x) => [x.label, f(x.key)]),
      ...CATEGORICAL_FIELDS.map((x) => [x.label, f(x.key)]),
      ['Discharge destination', f('disch_home') || f('disch_snf') || f('disch_ama')],
    ],
    [
      // The gap since a previous discharge only exists when there was one.
      ...UTILISATION_FIELDS.filter((x) => x.key !== 'days_since_prev' || Number(form.n_prior_adm) > 0)
        .map((x) => [x.label, f(x.key)]),
      ...ENCOUNTER_FLAGS.map((x) => [x.label, f(x.key)]),
      ...MEDICATION_COUNT_FIELDS.map((x) => [x.label, f(x.key)]),
      ...MEDICATION_FLAGS.map((x) => [x.label, f(x.key)]),
    ],
    [],
  ];
}
// "Diagnosis code" and "Diagnosis" are one requirement (either will do): name it once.
const missingNames = (rows) => [...new Set(rows.filter(([, ok]) => !ok)
  .map(([l]) => (l === 'Diagnosis code' || l === 'Diagnosis' ? 'Diagnosis (code or words)' : l)))];

function TypedPatient({ categoricals, canAdd, onUpload }) {
  const [form, setForm] = useState(blankForm);
  const [identity, setIdentity] = useState(emptyIdentity);
  const [calculating, setCalculating] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);       // the scored row, and the record it scored
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState(null);
  const [added, setAdded] = useState(null);
  const [step, setStep] = useState(0);              // 0 Patient, 1 This stay, 2 History, 3 Tests
  const [all, setAll] = useState(false);            // every step on one page (Review details)
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(null);         // { old_score, new_score, alert_created } once saved
  const [saveError, setSaveError] = useState(null);
  const [showMissing, setShowMissing] = useState(false);   // red outlines, after a blocked Next / Calculate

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
    setSaved(null);
    setSaveError(null);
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
    setSaved(null);
    setSaveError(null);
    setAll(false);
    setShowMissing(false);
  };

  // A doctor or nurse saves the changed details as the patient's new score. The server scores the
  // inputs itself (api/patient_rescore.commit_edit): no score is sent.
  const canSave = can(SAVE_SCORE_ROLES);
  const save = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      const raw = { ...supplied(form), ...(identity.discharge_date ? { discharge_date: identity.discharge_date } : {}) };
      setSaved(await commitPatientUpdate(result.linked.id, { raw_inputs: raw }));
    } catch (err) {
      setSaveError(err.message || 'The new score could not be saved.');
    } finally {
      setSaving(false);
    }
  };

  const missing = result ? missingForAdd(result.sent) : [];

  let status = 'Enter an ID from your list and we’ll fill in what we already have.';
  if (lookup?.status === 'loading') status = `Looking up ${lookup.id}...`;
  else if (lookup?.status === 'found' && linked) {
    status = (
      <>
        Filled from {lookup.id} on your patient list.
        {linked.reason ? ` ${linked.reason}` : ''}
        {(can(SOURCE_ROLES) && linked.vitals === 'simulated') ? ' The discharge vitals are simulated demo values.' : ''}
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

  const BAND = { high: '#c62828', medium: '#b45309', low: '#2e7d32' };
  const bandInk = (b) => BAND[String(b || '').toLowerCase()] || '#0e1b2a';
  const PRIMARY = 'flex h-12 w-full items-center justify-center gap-2 rounded-[10px] border-0 bg-[#0e1b2a] text-[15px] font-semibold text-white hover:bg-[#1d3046] disabled:cursor-not-allowed disabled:opacity-60';
  const SECONDARY = 'flex h-12 w-full items-center justify-center gap-2 rounded-[10px] border border-[#789aa2] bg-white text-[15px] font-medium text-[#0e1b2a] hover:bg-[#f3f7f8]';
  const last = STEPS.length - 1;
  const goTo = (n) => { setStep(n); window.scrollTo?.({ top: 0, behavior: 'smooth' }); };
  const byStep = requiredByStep(identity, form);
  const stepMissing = byStep.map(missingNames);
  const datesBackwards = hasValue(identity.admit_date) && hasValue(identity.discharge_date)
    && identity.admit_date > identity.discharge_date;
  const required = {
    required: new Set(byStep.flat().map(([l]) => l)),
    missing: new Set(byStep.flat().filter(([, ok]) => !ok).map(([l]) => l)),
    show: showMissing,
  };
  // The steps whose required fields are on screen now.
  const shownSteps = all ? [0, 1, 2] : [step];
  const missingShown = shownSteps.flatMap((i) => stepMissing[i]);
  const submit = (e) => {
    e.preventDefault();
    // Next checks the step on screen; Calculate checks every step.
    const checking = !all && step < last ? [step] : [0, 1, 2];
    const firstBad = checking.find((i) => stepMissing[i].length || (i === 0 && datesBackwards));
    if (firstBad !== undefined) {
      setShowMissing(true);
      if (!all && firstBad !== step) goTo(firstBad);
      else window.scrollTo?.({ top: 0, behavior: 'smooth' });
      return;
    }
    setShowMissing(false);
    if (!all && step < last) { goTo(step + 1); return; }
    calculate(e);
  };
  const review = () => { setResult(null); setAdded(null); setAddError(null); setAll(true); goTo(0); };
  const startOver = () => { reset(); goTo(0); };

  if (result) {
    return (
      <div className="grid items-start gap-5 text-[#0e1b2a] lg:grid-cols-3 animate-in fade-in duration-300">
        <section className="flex flex-col gap-[22px] rounded-xl border border-[#dfe7e9] bg-white p-6 shadow-[0_1px_3px_rgba(14,27,42,.06)] lg:col-span-2">
          <div className="flex items-start justify-between gap-5">
            <div className="flex flex-col gap-1.5">
              <span className="text-[12px] font-semibold uppercase tracking-[.06em] text-[#5a6b78]">Risk of readmission within 30 days</span>
              <div className="flex items-baseline gap-3">
                <span className="font-display text-[56px] font-semibold leading-none" style={{ color: bandInk(result.risk_band) }}>
                  {parseFloat(result.risk_score).toFixed(1)}%
                </span>
                <span className="text-[18px] font-semibold" style={{ color: bandInk(result.risk_band) }}>{result.risk_band} risk</span>
              </div>
            </div>
            {scoreGap !== null && (
              <span className="whitespace-nowrap rounded-[10px] bg-[#fff3e0] px-3 py-2 text-[13px] text-[#92400e]">
                {scoreGap < 0.05 ? 'Same as at discharge' : `Was ${result.linked.list.risk_score.toFixed(1)}% at discharge`}
              </span>
            )}
          </div>
          <div className="flex flex-col">
            <h2 className="m-0 mb-1 font-display text-[16px] font-semibold">Main reasons</h2>
            {(result.drivers || []).map((d, i) => (
              <div key={i} className="grid grid-cols-[28px_1fr] items-start gap-3.5 border-t border-[#f0f4f8] py-3.5">
                <span className="grid h-7 w-7 place-items-center rounded-full bg-[#fdecea] text-[13px] font-semibold text-[#c62828]">{i + 1}</span>
                <div className="flex flex-col gap-[3px]">
                  <span className="text-[15px] font-semibold">{d.label}{d.value !== null && d.value !== undefined && d.value !== '' ? ` (${d.value})` : ''}</span>
                  {d.bullets?.length > 0
                    ? <BulletList items={d.bullets} className="mt-1 text-sm" />
                    : d.explanation && <span className="text-[13px] text-[#5a6b78]">{d.explanation}</span>}
                </div>
              </div>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-1 border-t border-[#f0f4f8] pt-3.5 text-[13px] text-[#5a6b78]">
            <span>
              {saved ? `Saved to ${result.linked.id}’s record.`
                : scoreGap !== null && scoreGap >= 0.05
                ? (['none', 'feed'].includes(result.linked.basis)
                  ? 'Their full details aren’t held here, so this can differ from their list score.'
                  : result.linked.changed ? 'Differs from their list score because of the details you changed.' : 'Their list score used older details.')
                : result.linked ? `Preview only: ${result.linked.id}’s score on your list stays as it is.` : 'Preview only: nothing is saved yet.'}
            </span>
            <button type="button" onClick={review} className="ml-auto border-0 bg-transparent p-0 text-[13px] font-medium text-[#21836d] underline">Review details</button>
          </div>
        </section>

        <aside className="flex flex-col gap-3 rounded-xl border border-[#dfe7e9] bg-white p-6 shadow-[0_1px_3px_rgba(14,27,42,.06)]">
          <h2 className="m-0 mb-1 font-display text-[16px] font-semibold">What to do next</h2>
          {result.onList ? (
            <>
              {saved ? (
                <p className="m-0 flex items-start gap-1.5 text-[13px] font-medium text-green-800">
                  <CheckCircle size={14} className="mt-0.5 shrink-0" />
                  <span>
                    Saved. {result.onList}’s score is now {Number(saved.new_score).toFixed(1)}% (was {Number(saved.old_score).toFixed(1)}%).
                    {saved.alert_created ? ' Their care team has been alerted to the rise.' : ''}
                  </span>
                </p>
              ) : result.linked && canSave ? (
                <>
                  <p className="m-0 text-[13px] text-[#5a6b78]">
                    {result.linked.changed
                      ? `You changed ${result.onList}’s details. Save this as their new score so the care team works from it.`
                      : `${result.onList} is already on your list. Change their details to save a new score.`}
                  </p>
                  {result.linked.changed && (
                    <button type="button" onClick={save} disabled={saving} className={PRIMARY}>
                      {saving ? <><Loader2 size={16} className="animate-spin" />Saving...</> : 'Save as their new score'}
                    </button>
                  )}
                  {saveError && <p className="m-0 text-[13px] text-red-700">{saveError}</p>}
                </>
              ) : (
                <p className="m-0 text-[13px] text-[#5a6b78]">
                  {result.onList} is already on your list. Only their doctor or nurse can save a changed score.
                </p>
              )}
              <Link to={`/patients/${encodeURIComponent(result.onList)}`} className={`${saved || !(result.linked && canSave && result.linked.changed) ? PRIMARY : SECONDARY} no-underline`}>Open their record</Link>
            </>
          ) : added ? (
            <>
              <p className="m-0 flex items-center gap-1 text-[13px] font-medium text-green-800"><CheckCircle size={14} /> Added as {added.patient_id}.</p>
              <Link to={`/patients/${encodeURIComponent(added.patient_id)}`} className={`${PRIMARY} no-underline`}>Open their record</Link>
            </>
          ) : canAdd ? (
            <>
              <button type="button" onClick={add} disabled={adding || missing.length > 0}
                title={missing.length ? `Needs ${missing.join(' and ')}` : undefined} className={PRIMARY}>
                {adding ? <><Loader2 size={16} className="animate-spin" />Adding...</> : 'Add to your list'}
              </button>
              {missing.length > 0 && <p className="m-0 text-[13px] text-[#5a6b78]">To add them, fill in {missing.join(' and ')} and calculate again.</p>}
            </>
          ) : <AddNote />}
          {addError && <p className="m-0 text-[13px] text-red-700">{addError}</p>}
          <button type="button" onClick={startOver} className={SECONDARY}>Check another patient</button>
        </aside>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5 text-[#0e1b2a]">
      <div className="flex flex-wrap items-center gap-x-8 gap-y-3">
      <ol className="m-0 flex min-w-0 flex-1 list-none items-center gap-3 p-0" aria-label="Steps">
        {STEPS.map((label, i) => {
          // ✓ only for a step with something filled in - never for one merely opened or skipped.
          const filled = i === 0
            ? IDENTITY_KEYS.some((k) => hasValue(identity[k])) || hasValue(payer?.insurer) || hasValue(pharmacyId)
            : STEP_FIELDS[i].some((k) => hasValue(form[k]));
          const done = (all || i !== step) && filled && !stepMissing[i].length && !(i === 0 && datesBackwards);
          const here = !all && i === step;
          return (
            <li key={label} className="flex flex-1 items-center gap-2.5" aria-current={here ? 'step' : undefined}>
              <button type="button" onClick={() => { if (all) { setAll(false); goTo(i); } else if (i !== step) goTo(i); }}
                className="flex cursor-pointer items-center gap-2 rounded-md border-0 bg-transparent p-0 hover:opacity-80">
                <span className={`grid h-6 w-6 place-items-center rounded-full text-[12px] font-semibold ${
                  done ? 'bg-[#21836d] text-white' : here ? 'bg-[#0e1b2a] text-white' : 'border border-[#dfe7e9] bg-white text-[#5a6b78]'}`}>
                  {done ? '✓' : i + 1}
                </span>
                <span className={`whitespace-nowrap text-[13px] ${here ? 'font-semibold' : 'text-[#5a6b78]'}`}>{label}</span>
              </button>
              {i < last && <span className={`h-0.5 flex-1 rounded ${done ? 'bg-[#21836d]' : 'bg-[#dfe7e9]'}`} />}
            </li>
          );
        })}
      </ol>
      <button type="button" onClick={onUpload}
        className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border-0 bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700"><Upload size={15} aria-hidden="true" />Upload a CSV file</button>
      </div>

      {all && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#dfe7e9] bg-white px-6 py-4">
          <div>
            <h2 className="m-0 font-display text-[16px] font-semibold">All details</h2>
            <p className="m-0 mt-0.5 text-[13px] text-[#5a6b78]">Everything on one page. Change anything, then calculate again.</p>
          </div>
          <button type="button" onClick={() => { setAll(false); goTo(0); }}
            className="rounded-md border border-[#789aa2] bg-white px-3 py-1.5 text-sm font-medium text-[#0e1b2a] hover:bg-[#f3f7f8]">Go step by step</button>
        </div>
      )}
      <RequiredContext.Provider value={required}>
      {showMissing && (missingShown.length > 0 || (shownSteps.includes(0) && datesBackwards)) && (
        <div role="alert" className="flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 px-5 py-4 text-red-800">
          <AlertCircle size={20} className="mt-0.5 shrink-0" />
          <div className="text-sm">
            {missingShown.length > 0 && (
              <>
                <div className="font-semibold">Fill in {missingShown.length === 1 ? 'this field' : `these ${missingShown.length} fields`} to go on</div>
                <div className="mt-0.5 text-red-700">{missingShown.join(' · ')}</div>
              </>
            )}
            {shownSteps.includes(0) && datesBackwards && (
              <div className={missingShown.length ? 'mt-1.5 font-semibold' : 'font-semibold'}>The admission date is after the discharge date.</div>
            )}
          </div>
        </div>
      )}
      {(all || step === 0) && (
        <IdentityFields identity={identity} set={setId}
          reference={{ onLookup: runLookup, busy: lookup?.status === 'loading', status, below }} />
      )}
      <form onSubmit={submit} className="space-y-5">
        {(all || step === 0) && canAdd && !onList && (
          <section className="rounded-xl border border-[#dfe7e9] bg-white px-6 pb-6 pt-5 shadow-[0_1px_3px_rgba(14,27,42,.06)]">
            <h3 className="m-0 font-display text-[16px] font-semibold text-[#0e1b2a]">Insurance and pharmacy</h3>
            <p className="m-0 mb-4 mt-0.5 text-[13px] text-[#5a6b78]">Their insurer and pharmacy see them once they’re added.</p>
            <InsurerPicker value={payer} onChange={setPayer} idPrefix="add-payer" />
            <div className="mt-3 sm:w-1/2 sm:pr-1.5"><PharmacySelect value={pharmacyId} onChange={setPharmacyId} /></div>
          </section>
        )}
        {(all || step > 0) && (
          <MimicPatientForm form={form} set={set} categoricals={categoricals} showDischargeDate={false}
            step={all ? undefined : ['stay', 'history', 'tests'][step - 1]} />
        )}

        {error && <ErrorBox title="Could not calculate">{error}</ErrorBox>}

        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-[#f0f4f8] pt-2">
          {!all && step > 0
            ? <button type="button" onClick={() => goTo(step - 1)} className="rounded-[10px] border-0 bg-transparent px-[18px] py-3 text-[15px] font-medium text-[#0e1b2a] hover:bg-white">Back</button>
            : <span />}
          <div className="flex items-center gap-4">
            {linked?.basis === 'stored' && <span className="text-[13px] text-[#5a6b78]">Filled from {lookup.id}.</span>}
            <button type="submit" disabled={calculating}
              className="flex items-center gap-2 rounded-[10px] border-0 bg-[#0e1b2a] px-[18px] py-3 text-[15px] font-semibold text-white hover:bg-[#1d3046] disabled:cursor-not-allowed disabled:opacity-60">
              {calculating ? <><Loader2 size={18} className="animate-spin" />Calculating...</>
                : !all && step < last ? `Next: ${STEPS[step + 1].replace(' (optional)', '').toLowerCase()}` : 'Calculate risk'}
            </button>
          </div>
        </div>
      </form>
      </RequiredContext.Provider>
    </div>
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
          One patient per row, up to 500. Nothing is saved until you add them.
        </p>
        <div className="flex flex-wrap gap-3">
          <button type="button" onClick={downloadTemplate}
            className="inline-flex items-center gap-1.5 rounded-md border border-gray-300 bg-white px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50">
            <Download size={15} /><span>Download template</span>
          </button>
          <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border-0 bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700">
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
                    className="px-5 py-2 bg-ns-navy text-white rounded-lg text-sm font-semibold hover:bg-blue-900 transition-colors flex items-center justify-center space-x-2 disabled:opacity-60 disabled:cursor-not-allowed">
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
    <div className="px-4 pb-16 pt-6 text-[#0e1b2a] sm:px-8 animate-in fade-in duration-500">
      <div className="mx-auto flex w-full max-w-[1040px] flex-col gap-5">
        {tab === 'type'
          ? <TypedPatient categoricals={categoricals} canAdd={canAdd} onUpload={() => setTab('upload')} />
          : (
            <>
              <div className="flex justify-end">
                <button type="button" onClick={() => setTab('type')}
                  className="rounded-md border border-gray-300 bg-white px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50">Score one patient</button>
              </div>
              <UploadedPatients canAdd={canAdd} />
            </>
          )}
      </div>
    </div>
  );
}
