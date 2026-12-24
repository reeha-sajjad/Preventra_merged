import React, { useEffect, useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { LayoutDashboard, HeartPulse, BarChart, UserPlus, Info, Stethoscope, UsersRound, ClipboardList, X,
         FlaskConical, Settings, CalendarClock, Pill, List, ChevronLeft, ChevronRight, Building2 } from 'lucide-react';
import { getFollowUpsWaiting, FOLLOWUPS_CHANGED } from '../api';
import { readClaims } from '../api/auth';
import { can, INSURER_ROLES, OVERVIEW_ROLES, STAFF_ROLES, CONSOLE_ROLES, STUDIO_ROLES, MY_PATIENTS_ROLES, FOLLOWUP_HANDLE_ROLES,
         PHARMACY_ROLES, OUTCOME_ROLES, SCORE_ROLES, ABOUT_ROLES, ORG_VIEW_ROLES, ROLE_LABELS } from '../roles';
import AppSwitcher from './AppSwitcher';

// Below `md` the sidebar is an off-canvas drawer; at `md` and above it is the
// static column it has always been. One component rather than two, so a nav
// item cannot be added to the desktop menu and forgotten on mobile.
export default function Sidebar({ open = false, onClose = () => {} }) {
  const location = useLocation();
  // Desktop only, as in GLP-1: the mobile drawer always opens full width.
  const [collapsed, setCollapsed] = useState(false);
  const isCollapsed = collapsed && !open;

  // Navigating closes the drawer. Without this the menu stays open on top of
  // the page the user just asked for.
  useEffect(() => { onClose(); }, [location.pathname]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => e.key === 'Escape' && onClose();
    document.addEventListener('keydown', onKey);
    // Stop the page behind the drawer scrolling under the user's finger.
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = previous;
    };
  }, [open, onClose]);

  // Follow-up requests nobody has taken yet, for the badge on "Follow-ups".
  // Re-read on every page change, and at once when this tab takes, finishes
  // or creates one (FOLLOWUPS_CHANGED), so the count never lags a click.
  const [waiting, setWaiting] = useState(0);
  useEffect(() => {
    if (!can(FOLLOWUP_HANDLE_ROLES)) return undefined;
    let live = true;
    const refresh = () => getFollowUpsWaiting()
      .then((d) => { if (live) setWaiting(d.waiting || 0); }).catch(() => {});
    refresh();
    window.addEventListener(FOLLOWUPS_CHANGED, refresh);
    return () => { live = false; window.removeEventListener(FOLLOWUPS_CHANGED, refresh); };
  }, [location.pathname]);

  const role = readClaims()?.role;
  const isPatient = role === 'patient' || role === 'caretaker';
  // Each role's pages - hidden, not dimmed, for everyone else. The server
  // refuses them anyway; this keeps the menu to what the user can use.
  // Doctors and nurses have no Overview: "My patients" is their home.
  const navItems = isPatient ? [
    { name: role === 'caretaker' ? 'People I care for' : 'My health', path: '/', icon: <HeartPulse size={20} /> },
    { name: 'Settings', path: '/settings', icon: <Settings size={20} /> },
  ] : [
    // Overview, Analytics and System: the same headings, in the same places, as GLP-1's menu.
    ...(can(INSURER_ROLES) ? [{ name: 'Members', path: '/', icon: <UsersRound size={20} />, group: 'Overview' },
                              { name: 'All members', path: '/patients', icon: <List size={20} />, group: 'Overview' }]
      : can(OVERVIEW_ROLES) ? [{ name: 'Overview', path: '/', icon: <LayoutDashboard size={20} />, group: 'Overview' }] : []),
    ...(can(MY_PATIENTS_ROLES) ? [{ name: 'My patients', path: '/', icon: <LayoutDashboard size={20} />, group: 'Overview' }] : []),
    // A pharmacy's patient list is its home page.
    ...(can(PHARMACY_ROLES) ? [{ name: 'Pharmacy', path: '/', icon: <Pill size={20} />, group: 'Overview' }]
      : can(INSURER_ROLES) ? []                              // "All members", above
      : [{ name: 'Patients', path: '/patients', icon: <ClipboardList size={20} />, group: 'Overview' }]),
    ...(can(STAFF_ROLES) ? [{ name: 'Staff', path: '/staff', icon: <UsersRound size={20} />, group: 'Overview' }] : []),
    ...(can(FOLLOWUP_HANDLE_ROLES)
      ? [{ name: 'Follow-ups', path: '/follow-ups', icon: <CalendarClock size={20} />, badge: waiting, group: 'Overview' }] : []),
    ...(can(CONSOLE_ROLES) ? [{ name: 'Clinician Console', path: '/doctor', icon: <Stethoscope size={20} />, group: 'Overview' }] : []),
    ...(can(SCORE_ROLES)
      ? [{ name: 'Score a patient', path: '/manual-entry', icon: <UserPlus size={20} />, group: 'Overview' }]
      : []),
    // Analytics is the Outcomes page (/outcomes); the old charts page was folded into it and the Overview.
    ...(can(OUTCOME_ROLES) ? [{ name: 'Analytics', path: '/outcomes', icon: <BarChart size={20} />, group: 'Analytics' }] : []),
    ...(can(STUDIO_ROLES) ? [{ name: 'Model Studio', path: '/model-studio', icon: <FlaskConical size={20} />, group: 'Analytics' }] : []),
    ...(can(ABOUT_ROLES) ? [{ name: 'About Preventra', path: '/about', icon: <Info size={20} />, group: 'System' }] : []),
    // Everyone's own account and password; admins also manage users there.
    { name: 'Settings', path: '/settings', icon: <Settings size={20} />, group: 'System' },
  ];
  // Consecutive items with the same group sit under one heading (none for patients and caretakers).
  const groups = navItems.reduce((out, item) => {
    const last = out[out.length - 1];
    if (last && last.name === (item.group || null)) last.items.push(item);
    else out.push({ name: item.group || null, items: [item] });
    return out;
  }, []);

  return (
    <>
      {/* Backdrop, mobile only. Tapping it closes the drawer. */}
      <div
        onClick={onClose}
        aria-hidden="true"
        className={`fixed inset-0 z-40 bg-black/50 transition-opacity md:hidden ${
          open ? 'opacity-100' : 'pointer-events-none opacity-0'
        }`}
      />

      {/* Shared chrome (styles/preventra-tokens.css): same width, brand block and links as GLP-1. */}
      <div
        className={`p-sidebar fixed inset-y-0 left-0 z-50 flex h-full shrink-0 flex-col transition-transform duration-200 ease-out md:static md:translate-x-0 ${
          open ? 'translate-x-0' : '-translate-x-full'
        }`}
        style={{ width: isCollapsed ? 'var(--p-sidebar-w-collapsed)' : 'var(--p-sidebar-w)' }}
      >
        <div className="p-brand justify-between">
          <div className="flex min-w-0 items-center gap-2.5">
            {/* Shield only, not the full lockup: the logo stacks the mark above
                the wordmark, which collapses into a smudge at this height. The
                word is already set in text beside it. */}
            <img src="/logo-mark.png" alt="Preventra" />
            {!isCollapsed && (
              <div className="min-w-0">
                <div className="p-brand-name">Preventra</div>
                <div className="p-brand-app">Readmission Prevention</div>
              </div>
            )}
          </div>
          <button
            onClick={onClose}
            aria-label="Close menu"
            className="-mr-2 rounded-md p-2 text-white/70 hover:bg-white/10 hover:text-white md:hidden"
          >
            <X size={20} />
          </button>
        </div>

        {/* Role - assigned by an administrator, so shown here, never chosen
            (as in GLP-1's AppShell). Display only: read from the token. */}
        {!isCollapsed && (
          <div className="mx-3 mt-4 mb-2 rounded-lg bg-white/[0.06] px-3 py-2">
            <div className="p-nav-section">Role</div>
            <div className="mt-0.5 flex items-center gap-1.5 text-[12px] font-medium text-white/80">
              {can(ORG_VIEW_ROLES) ? <Building2 size={12} aria-hidden="true" /> : <Stethoscope size={12} aria-hidden="true" />}
              {ROLE_LABELS[role] || 'Care team'}
            </div>
          </div>
        )}

        <nav className="flex-1 space-y-0.5 overflow-y-auto px-2 py-2">
          {groups.map((g, gi) => (
          <React.Fragment key={g.name || gi}>
            {g.name && !isCollapsed && <div className={`p-nav-section px-3 pb-1 ${gi ? 'pt-4' : 'pt-3'}`}>{g.name}</div>}
          {g.items.map((item) => (
            <NavLink
              key={item.path}
              to={item.path}
              end={item.path === '/'}
              // The pathname effect below covers real navigation. This covers
              // tapping the item for the page you are already on, which is not
              // a navigation and would otherwise leave the drawer sitting open
              // over the page it just failed to change.
              onClick={onClose}
              title={isCollapsed ? item.name : undefined}
              className={({ isActive }) => `p-nav-link ${isActive ? 'active' : ''}`}
            >
              {React.cloneElement(item.icon, { size: 17, className: 'shrink-0', 'aria-hidden': true })}
              {!isCollapsed && <span className="flex-1 truncate">{item.name}</span>}
              {!isCollapsed && item.badge > 0 && (
                <span className="min-w-[20px] rounded-full bg-risk-high px-1.5 text-center text-xs font-bold leading-5 text-white"
                      aria-label={`${item.badge} waiting`}>
                  {item.badge > 99 ? '99+' : item.badge}
                </span>
              )}
            </NavLink>
          ))}
          </React.Fragment>
          ))}
        </nav>

        {/* Renders nothing unless the portal handed over a token; the Role card at the top still names the role. */}
        {/* Switch app, account and sign out: the shared footer, same as GLP-1's. */}
        <AppSwitcher onNavigate={onClose} collapsed={isCollapsed} />


        {/* Collapse toggle, desktop only (as in GLP-1). */}
        <div className="hidden border-t border-white/10 p-2 md:block">
          <button type="button" onClick={() => setCollapsed((c) => !c)} className="p-collapse-btn"
                  aria-label={isCollapsed ? 'Expand menu' : 'Collapse menu'}>
            {isCollapsed ? <ChevronRight size={16} /> : <ChevronLeft size={16} />}
            {!isCollapsed && <span>Collapse</span>}
          </button>
        </div>
      </div>
    </>
  );
}