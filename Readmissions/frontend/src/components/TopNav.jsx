import React from 'react';
import { useLocation } from 'react-router-dom';
import { Menu, Building2, Stethoscope } from 'lucide-react';
import AlertsBell from './AlertsBell';
import HospitalPicker from './HospitalPicker';
import { readClaims } from '../api/auth';
import { can, INSURER_ROLES, MY_PATIENTS_ROLES, PHARMACY_ROLES, ORG_VIEW_ROLES, ROLE_LABELS } from '../roles';

export default function TopNav({ onMenuClick = () => {} }) {
  const location = useLocation();

  const getPageTitle = (path) => {
    if (path === '/') return readClaims()?.role === 'patient' ? 'My health'
      : readClaims()?.role === 'caretaker' ? 'People I care for'
      : readClaims()?.role === 'insurer' ? 'Members'
      : can(PHARMACY_ROLES) ? 'Pharmacy' : can(MY_PATIENTS_ROLES) ? 'My patients' : 'Overview';
    if (path.startsWith('/person/')) return 'Their summary';
    if (path === '/patients' && can(INSURER_ROLES)) return 'All members';
    if (path === '/patients') return 'Patients';
    if (path.startsWith('/patients/')) return can(INSURER_ROLES) ? 'Member Detail' : 'Patient Detail';
    if (path === '/staff') return 'Staff';
    if (path === '/follow-ups') return 'Follow-ups';
    if (path === '/settings') return 'Settings';
    if (path === '/outcomes') return 'Analytics';
    if (path === '/manual-entry') return 'Check readmission risk';
    if (path === '/doctor') return 'Clinician Console';
    if (path === '/upload') return 'Pipeline Upload';
    if (path === '/about') return 'About Preventra';
    return 'Preventra';
  };

  const title = getPageTitle(location.pathname);
  const now = new Date();
  const role = readClaims()?.role;
  const roleLabel = ROLE_LABELS[role] || 'Care team';
  const orgView = can(ORG_VIEW_ROLES);

  return (
    <header className="p-topnav flex shrink-0 items-center justify-between gap-3 px-4 sm:px-6">
      <div className="flex min-w-0 items-center gap-2">
        <button
          onClick={onMenuClick}
          aria-label="Open menu"
          className="-ml-1 rounded-md p-2 text-gray-600 hover:bg-gray-100 hover:text-gray-900 md:hidden"
        >
          <Menu size={22} />
        </button>
        <h1 className="p-topnav-title truncate">{title}</h1>
      </div>

      <div className="flex shrink-0 items-center gap-2 sm:gap-4">
        <HospitalPicker />
        <AlertsBell />
        {/* Role pill, as in GLP-1's AppShell: icon only on a phone. Display only.
            The superadmin's hospital picker needs the room, so theirs waits for
            a wide window (xl); the sidebar's Role card names it at every size. */}
        <div className={`${role === 'superadmin' ? 'hidden xl:flex' : 'flex'} items-center gap-2 rounded-full px-3 py-1.5 text-xs font-medium ${
          orgView ? 'bg-blue-50 text-blue-700' : 'bg-green-50 text-green-700'}`}>
          {orgView ? <Building2 size={12} aria-hidden="true" /> : <Stethoscope size={12} aria-hidden="true" />}
          <span className="sr-only sm:not-sr-only">{roleLabel}</span>
        </div>
        {/* The full timestamp wraps to three lines on a phone and pushed the
            header to 133px tall. Narrow screens get the time only; the date is
            the same day in every realistic use of this screen. */}
        <div className="text-sm font-medium text-gray-500">
          <span className="hidden lg:inline">Last updated: </span>
          <span className="hidden sm:inline">{now.toLocaleString()}</span>
          <span className="sm:hidden">
            {now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
          </span>
        </div>
      </div>
    </header>
  );
}