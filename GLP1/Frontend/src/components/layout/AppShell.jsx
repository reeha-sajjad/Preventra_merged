import { useEffect, useRef, useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { useRole } from '../../context/RoleContext';
import { useAuth } from '../../context/AuthContext';
import {
  LayoutDashboard, Users, UserCircle, PieChart, TrendingDown, UsersRound,
  Calculator, Settings, ChevronLeft, ChevronRight,
  Building2, Stethoscope, AlertTriangle, LogOut, Menu, X, ExternalLink, CalendarClock, ListChecks, Pill, List, HeartPulse, ArrowUpRight,
} from 'lucide-react';
import { api } from '../../data/api';
import HospitalPicker from '../hospital/HospitalPicker';
import NotificationBell from './NotificationBell';
import { PageBoundary } from '../shared/PageBoundary';

// Sidebar footer (shared with Readmissions' AppSwitcher).
const READMISSIONS_URL = (import.meta.env.VITE_READMISSIONS_URL ?? 'https://readmission-frontend-production.up.railway.app').replace(/\/$/, '');
const ROLE_NAMES = {
  superadmin: 'Superadmin', hospital_admin: 'Hospital admin', doctor: 'Doctor', nurse: 'Hospital nurse',
  case_manager: 'Case manager', insurer: 'Insurer', pharmacy: 'Pharmacy', caretaker: 'Caretaker', patient: 'Patient',
};
const initialsOf = (text = '') => {
  const parts = text.split('@')[0].replace(/[._-]+/g, ' ').trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] || '') + (parts[1]?.[0] || parts[0]?.[1] || '')).toUpperCase() || '?';
};

// `section` is the menu heading an item sits under. `only` names the RoleContext flag a page needs; pages for other roles are
// hidden, not dimmed (the backend refuses them anyway).
const NAV_ITEMS = [
  { section: 'overview', to: '/',         icon: LayoutDashboard, label: 'Overview',             primary: null, only: 'hasOverviewHome' },
  { section: 'overview', to: '/',         icon: ListChecks,      label: 'Today',                primary: null, only: 'isCaseManager' },
  { section: 'overview', to: '/overview', icon: LayoutDashboard, label: 'Hospital overview',    primary: null, only: 'isCaseManager' },
  { section: 'overview', to: '/',         icon: Users,           label: 'Members',              primary: null, only: 'isInsurer' },
  { section: 'overview', to: '/patients', icon: List,            label: 'All members',          primary: null, only: 'isInsurer' },
  { section: 'overview', to: '/',         icon: LayoutDashboard, label: 'My patients',          primary: null, only: 'isCareTeam' },
  { section: 'overview', to: '/',         icon: Pill,            label: 'Pharmacy',             primary: null, only: 'isPharmacy' },
  { section: 'overview', to: '/patients', icon: Users,           label: 'Patients',             primary: null, only: 'listsPatients' },
  { section: 'overview', to: '/staff',    icon: UsersRound,      label: 'Staff',                primary: null, only: 'hasStaff' },
  { section: 'overview', to: '/follow-ups', icon: CalendarClock, label: 'Follow-ups',           primary: null, only: 'handlesFollowUps', badge: 'followups' },
  { section: 'analytics', to: '/segments', icon: PieChart,        label: 'Segment Explorer',     primary: null },
  { section: 'analytics', to: '/survival', icon: TrendingDown,    label: 'Survival Analysis',    primary: null },
  // { to: '/cost',     icon: DollarSign,      label: 'Cost-Effectiveness',   primary: 'cost' },
  { section: 'financial', to: '/budget',      icon: Calculator,     label: 'Budget Simulator',     primary: 'cost' },
  { section: 'financial', to: '/consequence', icon: AlertTriangle,  label: 'Cost of Inaction',     primary: 'cost' },
  // { to: '/settings', icon: Settings,        label: 'Settings & Data Info', primary: null },
];

const PAGE_TITLES = { '/settings': 'Settings' };

// `primary` marks who a page is mainly for: 'cost' pages for the roles that own
// the budget, 'care_team' pages for the people looking after patients. Pages
// meant for the other group are dimmed and badged, not hidden.
function NavItem({ item, collapsed, isCostView, extra = {}, badges = {} }) {
  const { to, icon: Icon, label, primary } = item;
  const mismatch = primary && (
    (primary === 'cost'      && !isCostView) ||
    (primary === 'care_team' &&  isCostView)
  );
  const badgeLabel = primary === 'cost' ? 'Finance' : 'Care team';
  const badgeColor = primary === 'cost' ? '#2E6DB4' : '#2E7D32';
  return (
    <NavLink
      key={to} to={to} {...extra}
      className={({ isActive }) => `p-nav-link ${isActive ? 'active' : ''}`}
      title={collapsed ? label : undefined}
      style={{ opacity: mismatch ? 0.5 : 1 }}
    >
      <Icon size={17} className="nav-icon flex-shrink-0" />
      {!collapsed && <span className="animate-fade-in truncate flex-1">{label}</span>}
      {!collapsed && item.badge && badges[item.badge] > 0 && (
        <span className="text-[10px] font-bold min-w-[18px] h-[18px] px-1 rounded-full flex items-center justify-center flex-shrink-0 ml-1"
              style={{ background: '#C62828', color: 'white' }}>
          {badges[item.badge] > 99 ? '99+' : badges[item.badge]}
        </span>
      )}
      {!collapsed && mismatch && (
        <span className="text-[8px] font-bold px-1.5 py-0.5 rounded-full flex-shrink-0 ml-1"
              style={{ background: `${badgeColor}28`, color: `${badgeColor}cc` }}>
          {badgeLabel}
        </span>
      )}
    </NavLink>
  );
}

export default function AppShell({ children }) {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const roleFlags = useRole();
  const { roleLabel, isCostView, isPatient: isPatientRole, isCaretaker, isCareTeam, handlesFollowUps, isInsurer, role } = roleFlags;
  // A caretaker's app is the patient's home page, so the same short menu.
  const isPatient = isPatientRole || isCaretaker;
  const { logout, user, token } = useAuth();
  const location = useLocation();
  // The content area is its own scroller and keeps its position between pages, so a new page could
  // open half-way down (on Cost of Inaction: straight onto the dark Payer ROI panel while the panels
  // above were still loading). Start every page at the top.
  const mainRef = useRef(null);
  useEffect(() => { mainRef.current?.scrollTo({ top: 0 }); }, [location.pathname]);
  const allowed = (item) => !item.only || roleFlags[item.only];

  // Follow-ups waiting for someone to take them - the sidebar badge.
  const [badges, setBadges] = useState({});
  useEffect(() => {
    if (!handlesFollowUps) return undefined;
    let live = true;
    const load = () => api.getFollowUps('active')
      .then((d) => { if (live) setBadges({ followups: d.counts.open }); }).catch(() => {});
    load();
    const t = setInterval(load, 60_000);
    return () => { live = false; clearInterval(t); };
  }, [handlesFollowUps, location.pathname]);

  const pageTitle = (isPatient && location.pathname === '/' ? (isCaretaker ? 'People I care for' : 'My health') : null)
    ?? (isCaretaker && location.pathname.startsWith('/person/') ? 'Their summary' : null)
    ?? NAV_ITEMS.find(n => n.to === location.pathname && allowed(n))?.label
    ?? PAGE_TITLES[location.pathname]
    ?? (location.pathname.startsWith('/patients/') ? (isInsurer ? 'Member detail' : 'Patient detail') : 'GLP-1 Platform');

  // The mobile drawer always shows the full-width sidebar, even if the user
  // collapsed it on desktop before shrinking the window.
  const isCollapsed = collapsed && !mobileOpen;

  // Escape closes the drawer.
  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e) => { if (e.key === 'Escape') setMobileOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mobileOpen]);

  return (
    <div className="flex h-screen overflow-hidden" style={{ background: 'var(--bg-canvas)' }}>
      {/* ── Mobile backdrop ─────────────────────────────────────── */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/40 lg:hidden"
          aria-hidden="true"
          onClick={() => setMobileOpen(false)}
        />
      )}

      {/* ── Sidebar ─────────────────────────────────────────────── */}
      <aside
        className={`p-sidebar fixed inset-y-0 left-0 z-40 flex flex-col h-full flex-shrink-0
          transition-transform duration-300 ease-in-out
          lg:static lg:translate-x-0 lg:z-auto lg:transition-all
          ${mobileOpen ? 'translate-x-0' : '-translate-x-full'}`}
        style={{
          // Shared chrome (styles/preventra-tokens.css): same width, colour and border as Readmissions.
          width: isCollapsed ? 'var(--p-sidebar-w-collapsed)' : 'var(--p-sidebar-w)',
        }}
      >
        {/* Logo */}
        <div className="p-brand">
          <img src="/logo-mark.png" alt="Preventra" />
          {!isCollapsed && (
            <div className="animate-fade-in overflow-hidden flex-1">
              <div className="p-brand-name">Preventra</div>
              <div className="p-brand-app">GLP-1 Analytics</div>
            </div>
          )}
          <button
            onClick={() => setMobileOpen(false)}
            aria-label="Close navigation"
            className="lg:hidden flex-shrink-0 w-8 h-8 rounded-lg flex items-center justify-center text-white/60 hover:text-white hover:bg-white/10 transition-colors"
          >
            <X size={18} />
          </button>
        </div>

        {/* Role - assigned by an administrator, so shown here, never chosen */}
        {!isCollapsed && (
          <div className="mx-3 mt-4 mb-2 rounded-lg px-3 py-2 animate-fade-in"
               style={{ background: 'rgba(255,255,255,0.06)' }}>
            <div className="text-[10px] text-white/30 uppercase tracking-widest">Role</div>
            <div className="flex items-center gap-1.5 text-[12px] font-medium text-white/80 mt-0.5">
              {isCostView || role === 'hospital_admin' ? <Building2 size={12} /> : <Stethoscope size={12} />}
              {roleLabel}
            </div>
          </div>
        )}

        {/* Nav links — any tap inside closes the mobile drawer */}
        <nav className="flex-1 overflow-y-auto px-2 py-2 space-y-0.5" onClick={() => setMobileOpen(false)}>
          {isPatient ? (<>
            {/* A patient sees their own record, in plain words, and their account settings. */}
            <NavLink to="/" end className={({ isActive }) => `p-nav-link ${isActive ? 'active' : ''}`}
              title={isCollapsed ? (isCaretaker ? 'People I care for' : 'My health') : undefined}>
              <UserCircle size={17} className="nav-icon flex-shrink-0" />
              {!isCollapsed && <span className="animate-fade-in">{isCaretaker ? 'People I care for' : 'My health'}</span>}
            </NavLink>
            {/* Their account and password (pages/Settings.jsx shows nothing else to them) */}
            <NavLink to="/settings" className={({ isActive }) => `p-nav-link ${isActive ? 'active' : ''}`}
              title={isCollapsed ? 'Settings' : undefined}>
              <Settings size={17} className="nav-icon flex-shrink-0" />
              {!isCollapsed && <span className="animate-fade-in">Settings</span>}
            </NavLink>
            </>
          ) : (<>
          {/* Section: Overview */}
          {!isCollapsed && <div className="p-nav-section px-3 pt-3 pb-1">Overview</div>}
          {NAV_ITEMS.filter((i) => i.section === 'overview' && allowed(i)).map(item => (
            <NavItem key={item.label} item={item} collapsed={isCollapsed} isCostView={isCostView}
              extra={item.to === '/' ? { end: true } : {}} badges={badges} />
          ))}

          {/* Section: Analytics */}
          {!isCollapsed && <div className="p-nav-section px-3 pt-4 pb-1">Analytics</div>}
          {NAV_ITEMS.filter((i) => i.section === 'analytics' && allowed(i)).map(item => (
            <NavItem key={item.label} item={item} collapsed={isCollapsed} isCostView={isCostView} />
          ))}

          {/* Section: Financial - only for the roles that own the budget; hidden,
              not dimmed, for everyone else (the backend refuses them anyway) */}
          {isCostView && !isCollapsed && (
            <div className="flex items-center gap-2 px-3 pt-4 pb-1">
              <div className="p-nav-section">Financial</div>
              <div className="text-[9px] bg-blue-500/30 text-blue-300 px-1.5 py-0.5 rounded-full">Primary</div>
            </div>
          )}
          {isCostView && NAV_ITEMS.filter((i) => i.section === 'financial' && allowed(i)).map(item => (
            <NavItem key={item.label} item={item} collapsed={isCollapsed} isCostView={isCostView} />
          ))}

          {/* Settings */}
          {!isCollapsed && <div className="p-nav-section px-3 pt-4 pb-1">System</div>}
          <NavLink to="/settings" className={({ isActive }) => `p-nav-link ${isActive ? 'active' : ''}`}
            title={isCollapsed ? 'Settings' : undefined}>
            <Settings size={17} className="nav-icon flex-shrink-0" />
            {!isCollapsed && <span className="animate-fade-in">Settings & Data Info</span>}
          </NavLink>
          </>)}
        </nav>
        {/* Switch app, account and sign out: the shared footer (styles/preventra-tokens.css),
            the same markup as Readmissions' AppSwitcher. */}
        <div className={`p-footer ${isCollapsed ? 'compact' : ''}`}>
          {user?.app_access?.includes('readmissions') && (
            <>
              {!isCollapsed && <div className="p-nav-section px-1">Switch app</div>}
              <a href={`${READMISSIONS_URL}/#token=${encodeURIComponent(token)}`}
                 title="Open Readmissions"
                 className={`p-switch-card ${isCollapsed ? 'compact' : ''}`}>
                <span className="p-switch-mark"><HeartPulse size={16} /></span>
                {!isCollapsed && (
                  <>
                    <span className="p-switch-text">
                      <span className="p-switch-name">Readmissions</span>
                      <span className="p-switch-sub">30-day readmission risk</span>
                    </span>
                    <ArrowUpRight size={15} className="p-switch-go" />
                  </>
                )}
              </a>
            </>
          )}
          <div className="p-account" style={isCollapsed ? { justifyContent: 'center', flexDirection: 'column', gap: 6 } : undefined}>
            <span className="p-avatar" title={user?.email}>{initialsOf(user?.name || user?.email)}</span>
            {!isCollapsed && (
              <span className="p-account-text">
                <span className="p-account-email" title={user?.email}>{user?.email}</span>
                <span className="p-account-role">{ROLE_NAMES[user?.role] || 'Signed in'}</span>
              </span>
            )}
            <button type="button" onClick={logout} className="p-signout" title="Sign out" aria-label="Sign out">
              <LogOut size={16} />
            </button>
          </div>
        </div>
        {/* Collapse toggle — desktop only */}
        <div className="hidden lg:block border-t border-white/10 p-2">
          <button
            onClick={() => setCollapsed(c => !c)}
            className="p-collapse-btn"
            aria-label={isCollapsed ? 'Expand menu' : 'Collapse menu'}
          >
            {isCollapsed ? <ChevronRight size={16} /> : <ChevronLeft size={16} />}
            {!isCollapsed && <span className="animate-fade-in">Collapse</span>}
          </button>
        </div>
      </aside>

      {/* ── Main area ────────────────────────────────────────────── */}
      <div className="flex flex-col flex-1 min-w-0 overflow-hidden">
        {/* Topnav */}
        <header className="p-topnav flex-shrink-0 flex items-center justify-between gap-3 px-4 lg:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <button
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
              className="lg:hidden flex-shrink-0 w-9 h-9 -ml-1 rounded-lg flex items-center justify-center text-gray-600 hover:bg-gray-100 transition-colors"
            >
              <Menu size={20} />
            </button>
            <div className="min-w-0">
              <h1 className="p-topnav-title truncate">{pageTitle}</h1>
              <p className="hidden sm:block text-xs text-gray-500 leading-none mt-0.5">GLP-1 Adherence & Cost Intelligence Platform</p>
            </div>
          </div>
          <div className="flex items-center gap-3 flex-shrink-0">
            <HospitalPicker />
            {(isCareTeam || role === 'case_manager' || role === 'hospital_admin' || role === 'pharmacy' || role === 'insurer' || isCaretaker) && <NotificationBell />}
            {/* Role indicator pill */}
            <div className="flex items-center gap-2 px-3 py-1.5 rounded-full text-xs font-medium"
                 style={{ background: isCostView || role === 'hospital_admin' ? '#E3F2FD' : '#E8F5E9',
                          color: isCostView || role === 'hospital_admin' ? '#1B4F8A' : '#2E7D32' }}>
              {isCostView || role === 'hospital_admin' ? <Building2 size={12} /> : <Stethoscope size={12} />}
              <span className="hidden sm:inline">{roleLabel}</span>
            </div>
            {/* Data freshness */}
            <div className="hidden md:block text-xs text-gray-500">
              Data as of <span className="font-medium text-gray-600">December 2026</span>
            </div>
          </div>
        </header>

        {/* Page content */}
        <main ref={mainRef} className="flex-1 overflow-auto p-4 lg:p-6">
          {/* A crash while a page loads stays inside the page and retries once (see PageBoundary). */}
          <PageBoundary key={location.pathname}>{children}</PageBoundary>
        </main>
      </div>
    </div>
  );
}