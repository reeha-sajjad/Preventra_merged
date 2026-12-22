import React from 'react';
import { ArrowUpRight, LogOut, Pill } from 'lucide-react';
import { getToken, readClaims, signOut } from '../api/auth';

// Moving between the two products without signing in again.
//
// The same hand-off the portal uses: a full navigation with the token in the
// URL *fragment*. A fragment is never sent to the server, so the token stays
// out of access logs, proxy logs and Referer headers. The receiving app reads
// it on load and strips it from the address bar.
//
// Nothing here grants access. `app_access` decides what to *show*; both
// backends check the signature themselves and will refuse a token that was not
// issued for them. Hiding a tile is a courtesy, not a control.
//
// Looks: the shared .p-footer / .p-switch-card / .p-account classes in
// styles/preventra-tokens.css, the same markup GLP-1's AppShell uses.
const GLP1_URL = (import.meta.env.VITE_GLP1_URL || '').replace(/\/$/, '');

// Display names for the fixed roles in api/auth.py:ROLES on the backend.
export const ROLE_LABELS = {
  superadmin: 'Superadmin', hospital_admin: 'Hospital admin', doctor: 'Doctor',
  nurse: 'Hospital nurse', case_manager: 'Case manager', insurer: 'Insurer', pharmacy: 'Pharmacy',
  caretaker: 'Caretaker', patient: 'Patient',
};

const initials = (text = '') => {
  const name = text.split('@')[0].replace(/[._-]+/g, ' ').trim();
  const parts = name.split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] || '') + (parts[1]?.[0] || parts[0]?.[1] || '')).toUpperCase() || '?';
};

export default function AppSwitcher({ onNavigate = () => {}, collapsed = false }) {
  const token = getToken();
  const claims = readClaims();

  // Opened directly rather than through the portal: there is no token to carry,
  // so sending someone to the other app would only land them on its login page.
  if (!token || !claims) return null;

  const granted = Array.isArray(claims.app_access) ? claims.app_access : [];
  const hasGlp1 = granted.includes('glp1');
  const role = ROLE_LABELS[claims.role] || 'Care team';

  const go = (e) => {
    e.preventDefault();
    if (!GLP1_URL) return;
    onNavigate();
    window.location.href = `${GLP1_URL}/#token=${encodeURIComponent(token)}`;
  };

  return (
    <div className={`p-footer ${collapsed ? 'compact' : ''}`}>
      {hasGlp1 && (
        <>
          {!collapsed && <div className="p-nav-section px-1">Switch app</div>}
          <a href={GLP1_URL || '#'} onClick={go}
             // Disabled rather than hidden when the URL is not configured: hiding it
             // looks identical to the account not having GLP-1 access.
             aria-disabled={!GLP1_URL}
             title={GLP1_URL ? 'Open GLP-1 Analytics' : 'VITE_GLP1_URL is not set'}
             className={`p-switch-card ${collapsed ? 'compact' : ''}`}>
            <span className="p-switch-mark"><Pill size={16} /></span>
            {!collapsed && (
              <>
                <span className="p-switch-text">
                  <span className="p-switch-name">GLP-1 Analytics</span>
                  <span className="p-switch-sub">{GLP1_URL ? 'Adherence & cost' : 'Not configured'}</span>
                </span>
                <ArrowUpRight size={15} className="p-switch-go" />
              </>
            )}
          </a>
        </>
      )}

      <div className="p-account" style={collapsed ? { justifyContent: 'center', flexDirection: 'column', gap: 6 } : undefined}>
        <span className="p-avatar" title={claims.email}>{initials(claims.name || claims.email)}</span>
        {!collapsed && (
          <span className="p-account-text">
            <span className="p-account-email" title={claims.email}>{claims.email}</span>
            <span className="p-account-role">{role}</span>
          </span>
        )}
        <button type="button" onClick={signOut} className="p-signout" title="Sign out" aria-label="Sign out">
          <LogOut size={16} />
        </button>
      </div>
    </div>
  );
}
