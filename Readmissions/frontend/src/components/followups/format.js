import { CalendarCheck, CheckCircle2, MinusCircle, PhoneOff, Send, UserX } from 'lucide-react';

// Shared by the follow-up card, the Follow-ups page and the dialogs. The same
// outcomes and words as GLP-1 (GLP1/Frontend/src/components/followups/format.js).

export const OUTCOMES = [
  { key: 'booked',      label: 'Appointment booked',        icon: CalendarCheck, tone: 'text-risk-low',
    hint: 'Booked in the hospital’s own system' },
  { key: 'resolved',    label: 'Resolved with the patient', icon: CheckCircle2,  tone: 'text-ns-navy',
    hint: 'Question answered or problem sorted on the call (refill, cost, prior authorisation…)' },
  { key: 'referred',    label: 'Referred to the care team', icon: Send,          tone: 'text-purple-700',
    hint: 'Passed to their doctor, nurse, pharmacist or behavioural health' },
  { key: 'declined',    label: 'Patient declined',          icon: UserX,         tone: 'text-amber-700',
    hint: 'Reached them, and they did not want the follow-up' },
  { key: 'unreachable', label: 'Unable to reach patient',   icon: PhoneOff,      tone: 'text-risk-medium',
    hint: 'Tried on 3 different days and could not get hold of them' },
  { key: 'not_needed',  label: 'No longer needed',          icon: MinusCircle,   tone: 'text-gray-500',
    hint: 'Already seen, or the request no longer applies' },
];

// An attempt that did not reach the patient (api/followups.py TRY_RESULTS).
export const TRY_RESULTS = [
  { key: 'no_answer',    label: 'No answer' },
  { key: 'voicemail',    label: 'Left a voicemail' },
  { key: 'busy',         label: 'Line busy / call dropped' },
  { key: 'call_back',    label: 'Asked to call back later' },
  { key: 'wrong_number', label: 'Wrong or disconnected number' },
  { key: 'text_sent',    label: 'Sent a text message' },
  { key: 'letter_sent',  label: 'Sent a letter' },
];

/** When the next attempt is due, in words: "due now", "due tomorrow 10:30". */
export function nextTry(iso) {
  if (!iso) return '';
  const at = new Date(iso);
  if (at.getTime() <= Date.now()) return 'due now';
  const time = at.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  const tomorrow = new Date(); tomorrow.setDate(tomorrow.getDate() + 1);
  if (at.toDateString() === new Date().toDateString()) return `due today ${time}`;
  if (at.toDateString() === tomorrow.toDateString()) return `due tomorrow ${time}`;
  return `due ${at.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })} ${time}`;
}

export function when(iso) {
  return iso ? new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '';
}

export function ago(iso) {
  if (!iso) return '';
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  return `${days} day${days === 1 ? '' : 's'} ago`;
}
