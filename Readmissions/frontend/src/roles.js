// Which pages and controls each role gets. The backend refuses everything
// else regardless (api/access.py); these lists only decide what the menu and
// the page offer, so nobody is shown a control that will be refused.
import { readClaims } from './api/auth';

export const OVERVIEW_ROLES = ['superadmin', 'hospital_admin', 'case_manager', 'insurer'];
export const STAFF_ROLES = ['superadmin', 'hospital_admin', 'case_manager'];
// Follow-up requests (api/followups.py): doctors and nurses ask; case managers
// arrange them, and hospital admins and the superadmin can step in.
export const FOLLOWUP_REQUEST_ROLES = ['doctor', 'nurse'];
export const FOLLOWUP_HANDLE_ROLES = ['superadmin', 'hospital_admin', 'case_manager'];
export const ASSIGN_ROLES = ['superadmin', 'hospital_admin', 'case_manager'];
// A case manager sees the whole hospital; "Assigned to me" narrows the Patients
// list to the patients they are named on (api/hospital.care_filter).
export const CASE_MANAGER_ROLES = ['case_manager'];
// Care notes and the "Update patient" page (api/access.py ACTIONS add_notes,
// edit_patients). Everyone else reads the notes but gets no box to type in.
export const NOTE_ROLES = ['superadmin', 'doctor', 'nurse', 'case_manager'];
export const EDIT_PATIENT_ROLES = ['superadmin', 'hospital_admin', 'doctor', 'nurse', 'case_manager'];
// Who finds a patient by insurance member ID (api/member_ids.py).
// An insurer's home is its members page (pages/InsurerHome.jsx); Overview moves to /overview.
export const INSURER_ROLES = ['insurer'];
export const MEMBER_LOOKUP_ROLES = ['superadmin', 'hospital_admin', 'case_manager', 'insurer'];
export const MANAGER_ROLES = ['superadmin', 'hospital_admin'];
// Registering a doctor for alert routing (api/access.py ACTIONS manage_doctors).
export const REGISTRY_ROLES = ['superadmin', 'hospital_admin'];
// Hospital admins and insurers open a patient's clinical details with a reason.
export const REASON_ROLES = ['hospital_admin', 'insurer'];
// The clinician console: a doctor's alert inbox, or for a nurse the alerts on
// their own patients. The roles that must give a reason per patient cannot
// read a whole inbox of clinical alerts.
export const CONSOLE_ROLES = ['superadmin', 'doctor', 'nurse', 'case_manager'];
// Who is told when their patients' risk goes up (api/access.py watch_risk).
// A doctor or nurse hears about their own patients only.
export const WATCH_ROLES = ['superadmin', 'doctor', 'nurse', 'case_manager'];
// Model Studio: training, comparing and deploying the hospital's own models
// (api/access.py manage_models). Hidden from hospital admins for now
// (2026-12-17); to put them back, add 'hospital_admin' here and in manage_models.
export const STUDIO_ROLES = ['superadmin'];
// Who calculates a risk score for a typed or uploaded patient, which writes
// nothing (api/access.py ACTIONS score_patients), and who may then ADD that
// patient to the list (add_patients - admins only, and only while the
// deployment has manual entry switched on).
export const SCORE_ROLES = ['superadmin', 'hospital_admin', 'doctor', 'nurse', 'case_manager'];
export const ADD_PATIENT_ROLES = ['superadmin', 'hospital_admin'];
// Who may save a score from Score a patient onto a patient already on the list, after changing
// their clinical details (api/main.py /update, edit_patients). Kept to the clinicians who change
// care; the server's edit_patients still lets the other roles edit from Update patient.
export const SAVE_SCORE_ROLES = ['doctor', 'nurse'];
// Who may re-run the models on a patient already on the list, with no typing
// (api/access.py ACTIONS rescore_patients).
export const RESCORE_ROLES = ['superadmin', 'hospital_admin', 'doctor', 'nurse', 'case_manager'];
// Cost and ROI figures (api/access.py ACTIONS view_costs). A case manager
// coordinates care and does not manage money: they see the counterfactual and
// the care plan, without the dollar figures.
export const COST_ROLES = ['superadmin', 'hospital_admin', 'doctor', 'nurse', 'insurer', 'patient'];
// The Outcomes page (api/access.py view_outcomes): acting on alerts and
// follow-ups, discharge plans, readmissions observed against expected, and what
// it saves. The dollar figures are for COST_ROLES only - the server leaves them
// out for a case manager, who sees the readmissions avoided as counts.
export const OUTCOME_ROLES = ['superadmin', 'hospital_admin', 'case_manager'];
// Where a figure comes from, how it was worked out, its caveats, and any
// mention of simulated or demo data (the Outcomes page, the demo banner, the
// patient trend panel, the Score a patient lookup).
// A display courtesy, not access control: the API still sends every field.
export const SOURCE_ROLES = ['superadmin'];
// The About page's model card: what the model is, what it was trained on, and
// how it performs (api/access.py ACTIONS view_model_metrics). The server
// refuses everyone else, so the page does not ask.
export const MODEL_CARD_ROLES = ['superadmin'];
// The About Preventra page itself (menu item and route). Superadmin only
// since 2026-12-23. A display choice, not access control: the page is static
// text apart from the model card, which MODEL_CARD_ROLES and the server gate.
export const ABOUT_ROLES = ['superadmin'];
// Adding or removing a patient's own checklist items and check-in questions
// (api/access.py ACTIONS customise_plan). Nurses and hospital admins tick but
// do not author.
export const CUSTOMISE_PLAN_ROLES = ['superadmin', 'doctor', 'case_manager'];
// Doctors and nurses: their own patients are their home page (GLP-1's
// CARE_TEAM_ROLES in RoleContext.jsx).
export const MY_PATIENTS_ROLES = ['doctor', 'nurse'];
// A pharmacy's staff: their patient list is their own page (pages/PharmacyHome.jsx);
// the backend shows them the overview only (api/access.py OVERVIEW_ONLY_ROLES).
export const PHARMACY_ROLES = ['pharmacy'];
// Shown with a building (blue) rather than a stethoscope (green) in the role
// card and top-bar pill - the same split as GLP-1's AppShell
// (RoleContext COST_VIEW_ROLES + hospital_admin). Display only.
export const ORG_VIEW_ROLES = ['superadmin', 'hospital_admin', 'insurer'];

export const ROLE_LABELS = {
  superadmin: 'Superadmin', hospital_admin: 'Hospital admin', doctor: 'Doctor', nurse: 'Hospital nurse',
  case_manager: 'Case manager', insurer: 'Insurer', pharmacy: 'Pharmacy', caretaker: 'Caretaker',
  patient: 'Patient',
};

export const myRole = () => readClaims()?.role || 'case_manager';
export const can = (roles) => roles.includes(myRole());