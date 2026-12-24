import { createContext, useContext, useState, useCallback } from 'react';
import { api, AUTH_BASE } from '../data/api';
import { startLeaving, showSigningOut, pause, endOnServer, SIGN_OUT_MIN_MS } from './signingOut';
import { PORTAL_URL, getToken, getTabUser, signInHere, replaceTabToken, signOutAllTabs,
         dropRefusedToken, signOutFromRelay } from './tabSession';

const AuthContext = createContext(null);

// Portal is a different origin — leaving the app entirely requires a real
// browser navigation, not a React Router route change.
export { PORTAL_URL };

const READMISSIONS_URL =
  (import.meta.env.VITE_READMISSIONS_URL ?? 'https://readmission-frontend-production.up.railway.app').replace(/\/$/, '');

/**
 * Called from main.jsx before anything renders. Handles an incoming
 * `#signout=1&chain=...` hop in the shared logout relay - what the Portal's own
 * Sign out sends through both apps so their open tabs sign out too, and what an
 * older cached bundle of the other app still sends. (This app's own Log out is
 * endSession() below and does not relay.) Clears this app's token, then forwards
 * the rest of the chain to the next app, or returns to the portal when the
 * chain is empty. Shows the "Signing out" screen meanwhile rather than a blank page.
 * Every open GLP-1 tab follows this sign-out.
 *
 * Returns true when it has taken over navigation, so main.jsx skips rendering.
 * That matters: `location.replace()` does not stop this document, and rendering
 * with no token would mount RedirectToPortal - painting the loading screen for
 * the duration of the hop and firing a second, competing navigation.
 */
export function receiveSignout() {
  const hash = window.location.hash || '';
  if (!hash.includes('signout=')) return false;
  const params = new URLSearchParams(hash.replace(/^#/, ''));
  if (!params.get('signout')) return false;

  history.replaceState(null, '', window.location.pathname + window.location.search);
  signOutFromRelay();

  const [nextKey, ...rest] = (params.get('chain') || '').split(',').filter(Boolean);
  const nextUrl = nextKey === 'readmissions' ? READMISSIONS_URL : null;
  // An unknown next hop ends the relay at the portal rather than stranding the
  // user here with no navigation at all.
  showSigningOut();
  window.location.replace(nextUrl
    ? `${nextUrl}/#signout=1${rest.length ? `&chain=${rest.join(',')}` : ''}`
    : PORTAL_URL);
  return true;
}

/**
 * Log out (refused = false): "Signing out..." for at least SIGN_OUT_MIN_MS while
 * the auth service ends this sign-in for both apps (never waited on past a few
 * seconds), then the portal's front page. No relay through the other app when
 * that worked: its stored copy of the token is refused by its backend from then
 * on. If the call failed or timed out (or there was no token to end), fall back
 * to the relay (`#signout=1&chain=readmissions`) so Readmissions still clears
 * its own copy.
 * The API client's 401 (refused = true): the token is already dead - skip the
 * call and the wait.
 *
 * The screen is plain DOM and no React state is touched, for the same reason as
 * `logout` below.
 */
export function endSession({ refused = false } = {}) {
  if (!startLeaving()) return;
  // Log out: every GLP-1 tab signs out with this one. A 401: only this tab's sign-in is dead.
  const token = refused ? dropRefusedToken() : signOutAllTabs();
  const leave = (viaRelay = false) => window.location.replace(
    `${String(PORTAL_URL).replace(/\/$/, '')}/#signout=1${viaRelay ? '&chain=readmissions' : ''}`);
  if (refused) { leave(); return; }
  Promise.all([pause(SIGN_OUT_MIN_MS),
               token ? endOnServer(`${String(AUTH_BASE).replace(/\/$/, '')}/auth/logout`, token) : false])
    .then(([, ended]) => leave(!ended), () => leave(true));
}

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => getToken());
  const [user, setUser] = useState(() => getTabUser());

  const _persist = (accessToken, userObj) => {
    signInHere(accessToken, userObj);
    setToken(accessToken);
    setUser(userObj);
  };

  const login = useCallback(async (email, password) => {
    const data = await api.login({ email, password });
    _persist(data.access_token, data.user);
    return data;
  }, []);

  const register = useCallback(async (email, password) => {
    const data = await api.register({ email, password });
    _persist(data.access_token, data.user);
    return data;
  }, []);

  // No more local login screen to fall back to — logging out means
  // leaving GLP-1 entirely and going back to the shared Portal.
  //
  // Navigate WITHOUT touching React state. Clearing token/user re-renders into
  // RedirectToPortal, whose effect navigates to the plain portal URL - and that
  // later navigation cancels this one, dropping `#signout`. The portal then
  // never clears its own session and shows the tiles, still signed in. The page
  // is leaving anyway; there is nothing to re-render for.
  const logout = useCallback(() => endSession(), []);

  // A fresh token for the same sign-in (after a password change): same
  // person, same session, same expiry.
  const replaceToken = useCallback((accessToken) => {
    replaceTabToken(accessToken);
    setToken(accessToken);
  }, []);

  return (
    <AuthContext.Provider
      // A pending account, or one still on a temporary password, is not signed
      // in as far as this app is concerned: it goes back to the portal, which
      // shows the "waiting for approval" or "set a new password" screen. The
      // backend refuses it data regardless; this only avoids a dead screen.
      value={{ token, user,
               isAuthenticated: !!token && user?.status !== 'pending' && !user?.must_change_password,
               login, register, logout, replaceToken }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>');
  return ctx;
}