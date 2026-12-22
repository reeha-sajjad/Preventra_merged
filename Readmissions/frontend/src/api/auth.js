// Shared-login token handling.
//
// This app does not sign anyone in. The portal does that, then redirects here
// with the token attached. All this module does is catch it on arrival, keep it
// for the session, and hand it to the API client.
//
// The token arrives in the URL *fragment* (`#token=...`), not the query string.
// A fragment is never sent to the server, so it stays out of access logs, proxy
// logs and Referer headers. It is stripped from the address bar immediately, so
// it cannot be copied off a shared screen or saved into a bookmark.

import { startLeaving, showSigningOut, pause, endOnServer, SIGN_OUT_MIN_MS } from './signingOut';

const STORAGE_KEY = 'shared_auth_token';
// When this tab got its token (ms). Compared with SIGNED_OUT_KEY below.
const RECEIVED_AT_KEY = 'shared_auth_token_at';
// localStorage, shared by every tab of this origin: when someone last signed
// out here. A time, never a credential.
const SIGNED_OUT_KEY = 'preventra.readmissions.signedOutAt';
const CHANNEL_NAME = 'preventra-readmissions-session';
const HANDOFF_WAIT_MS = 400;     // how long a new tab waits for an open tab to answer
// After the first valid answer, how much longer to listen for answers from other tabs.
const HANDOFF_SETTLE_MS = 120;
// The superadmin's hospital picker choice (api/index.js). Per tab, like the token;
// a new tab opened from a signed-in one starts on the same hospital.
export const ACTING_HOSPITAL_KEY = 'preventra.actingHospital';

let channel = null;        // this tab's BroadcastChannel, opened on first use
let signingOut = false;    // this tab is leaving signed out: never answer after that
let seenToken = false;     // this tab has held a token, so losing it means a sign-out

// The portal is the sign-in surface for both products. When it is configured,
// this app has somewhere to send people who are not signed in - and somewhere
// to send them back to on the way out. Without it (local development against a
// bare dashboard) the app behaves as it always did.
const PORTAL_URL = (import.meta.env.VITE_PORTAL_URL || '').replace(/\/$/, '');
const GLP1_URL = (import.meta.env.VITE_GLP1_URL || '').replace(/\/$/, '');
// The auth service is this same API (api/index.js API_BASE_URL) - re-derived here,
// not imported, because index.js imports this file.
const AUTH_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');

// Where a signed-out tab goes: the portal's front page, which drops its own copy
// of the session (`#signout=1`, no chain). Local development without a portal
// keeps the old reload, so a signed-out dashboard does not stay on screen.
//
// `viaRelay` is the fallback for a sign-out the auth service did not confirm: the
// portal's relay, which visits GLP-1 so it clears its own stored copy of the token
// (`#signout=1&chain=glp1`; GLP-1 then returns to the portal's front page).
function leaveSignedOut(viaRelay = false) {
  const hash = viaRelay ? '#signout=1&chain=glp1' : '#signout=1';
  window.location.replace(PORTAL_URL ? `${PORTAL_URL}/${hash}` : window.location.pathname);
}

/**
 * Called once before the app renders, before requireSession(). Receives a
 * `#signout=1&chain=...` hop of the relay - what the Portal's own Sign out sends
 * through both apps so their open tabs sign out too (and what an older cached
 * bundle of the other app still sends). An app's own Sign out is signOut() below
 * and does not relay. Clears this app's own token, then either forwards the
 * remaining chain to the next app, or returns to the portal if the chain is
 * empty. Shows the "Signing out" screen meanwhile rather than a blank page.
 * Returns true when it has taken over navigation, so main.jsx can skip
 * rendering (and skip requireSession(), which would otherwise redirect too).
 */
export function receiveSignout() {
  const hash = window.location.hash || '';
  if (!hash.includes('signout=')) return false;

  const params = new URLSearchParams(hash.replace(/^#/, ''));
  if (!params.get('signout')) return false;

  window.history.replaceState(null, '', window.location.pathname);
  // A relay hop is a sign-out too: every open tab of this app follows it, even
  // when this tab (a fresh one in the chain) never held the token itself.
  announceSignOut();
  clearToken();

  const chain = (params.get('chain') || '').split(',').filter(Boolean);
  if (chain.length > 0) {
    const [nextKey, ...rest] = chain;
    const nextUrl = nextKey === 'glp1' ? GLP1_URL : null;
    if (nextUrl) {
      showSigningOut();
      window.location.replace(
        `${nextUrl}/#signout=1${rest.length ? `&chain=${rest.join(',')}` : ''}`
      );
      return true;
    }
  }
  showSigningOut();
  window.location.replace(PORTAL_URL || window.location.pathname);
  return true;
}
// sessionStorage, not localStorage: the session ends when the last tab of this
// app closes, so a shared workstation does not stay signed in. A new tab is not
// sent back to sign in, though - it asks an open tab for the token (see "Tabs of
// this origin share one sign-in" at the end of this file).
const store = () => {
  try {
    return window.sessionStorage;
  } catch {
    return null; // private mode, or a blocked origin - degrade, do not throw
  }
};

/** Read a `token` value out of the URL fragment, if one is there. */
function tokenFromFragment() {
  const hash = window.location.hash || '';
  if (!hash.includes('token=')) return null;
  const value = new URLSearchParams(hash.replace(/^#/, '')).get('token');
  return value && value.trim() ? value.trim() : null;
}

/**
 * Capture a token handed over by the portal. Call once, before the app renders.
 *
 * Returns true when a token was captured on this load, so a caller can tell a
 * fresh hand-off from an existing session if it ever needs to.
 */
export function captureTokenFromUrl() {
  const token = tokenFromFragment();
  if (!token) return false;

  // A token handed over just now is newer than any sign-out recorded so far,
  // even if the clock has been set back since.
  storeToken(token, Math.max(Date.now(), signedOutAt() + 1));

  // Drop the fragment without adding a history entry, so Back does not walk the
  // user onto a URL that still carries their credential.
  const { pathname, search } = window.location;
  window.history.replaceState(null, '', `${pathname}${search}`);
  return true;
}

/** The token for this session, or null when nobody arrived through the portal
 *  - or when someone signed out in another tab since this tab got it. */
export function getToken() {
  const token = store()?.getItem(STORAGE_KEY) || null;
  if (!token) return null;
  const out = signedOutAt();
  if (out && out >= receivedAt()) { clearToken(); return null; }
  seenToken = true;
  return token;
}

/** Swap in a fresh token for this session - after a password change, the
 *  auth service hands back one carrying the updated account. Same sign-in,
 *  same expiry; only the claims are newer. */
export function replaceToken(token) {
  if (token) store()?.setItem(STORAGE_KEY, token);
}

export function clearToken() {
  store()?.removeItem(STORAGE_KEY);
  store()?.removeItem(RECEIVED_AT_KEY);
}

/** Has this token passed its expiry? A token the backend will refuse is not a
 *  session, and treating it as one is what produces a dashboard that renders
 *  and then 401s on every request. */
function isExpired(claims) {
  const exp = claims?.exp;
  return typeof exp === 'number' && exp * 1000 <= Date.now();
}

/**
 * Sign out: "Signing out..." for at least a second, while the auth service ends
 * this sign-in for both products (POST /auth/logout, never waited on past a few
 * seconds), then the portal's front page. No relay through the other app when
 * that worked: its stored copy of the token is refused by its backend from then
 * on. If the call failed or timed out (or there was no token to end), fall back
 * to the relay (`#signout=1&chain=glp1`) so GLP-1 still clears its own copy.
 * Every other open tab of this app signs out with this one.
 *
 * Deliberately NOT the app-switcher hand-off - no `#token=` on the URL. The
 * point of signing out is to arrive at the portal without a session.
 *
 * With no portal configured there is nowhere to go, so reload instead: the
 * token is gone either way, and the reload makes that visible rather than
 * leaving a dashboard on screen that looks signed in.
 *
 * `replace()`, not a normal navigation: a normal navigation pushes a new
 * history entry and leaves the dashboard as the previous one, so Back returns
 * to it - often served from bfcache without re-running the session check,
 * which looks exactly like sign-out having failed. `replace()` overwrites the
 * dashboard entry instead, so Back skips past it.
 */
export function signOut() {
  if (!startLeaving()) return;      // the screen is up; a second click or an in-flight 401 is ignored
  const token = getToken();         // read before clearing: the auth service needs it
  // Every other open tab of this app signs out with this one, and none of them
  // may hand the token to a tab opened afterwards. Only a tab that still holds a
  // live token announces. One whose token is already gone (a sign-out was
  // announced, or it never had one) must not announce again: that would stamp a
  // newer time and end a sign-in made since in another tab.
  if (signingOut) { /* already leaving: a sign-out was announced, do not announce a newer one */ }
  else if (token) announceSignOut();
  else signingOut = true;   // never held a live token: no session to end for the other tabs
  clearToken();
  Promise.all([pause(SIGN_OUT_MIN_MS),
               token ? endOnServer(`${AUTH_BASE_URL}/auth/logout`, token) : false])
    .then(([, ended]) => leaveSignedOut(!ended), () => leaveSignedOut(true));
}

/**
 * The API said 401: this sign-in is over (expired, ended in another browser or
 * app, or the account was removed). The token is already refused, so there is
 * nothing to end on the server and no reason to hold the person at a "Signing
 * out" screen - straight to the portal.
 *
 * Deliberately does NOT announce to other tabs: an old tab whose sign-in ended
 * elsewhere must not sign out a newer sign-in held by another tab of this app.
 * A tab holding the same dead token gets its own 401.
 */
export function sessionRefused() {
  if (!startLeaving()) return;
  signingOut = true;          // never hand this dead token to a new tab
  clearToken();
  leaveSignedOut();
}

/**
 * Called once before the app renders. Sends anyone without a usable session to
 * the portal, and returns true when it has done so, so the caller can skip
 * rendering a screen that is about to be navigated away from.
 *
 * This is a routing convenience, not a security control. The data is protected
 * by the API key and, on the protected routes, by the token signature the
 * backend checks - never by whether this function ran.
 */
export function requireSession() {
  if (!PORTAL_URL) return false;          // nowhere to send anyone; carry on

  // A pending account, or one still on a temporary password, also goes back:
  // the portal shows it the "waiting for approval" or "set a new password"
  // screen. The backend refuses it data either way.
  const claims = readClaims();
  if (claims && !isExpired(claims) && claims.status !== 'pending'
      && !claims.must_change_password) return false;

  clearToken();                            // expired tokens do not linger
  window.location.replace(PORTAL_URL);     // replace: Back must not return here
  return true;
}

/**
 * Claims carried by the current token, without verifying it.
 *
 * Read-only convenience for the UI - to greet someone by name, or to hide a
 * control they cannot use. It proves nothing: the payload is base64, not
 * ciphertext, and anyone can edit it. Every decision that matters is made by
 * the backend, which checks the signature. Never gate anything real on this.
 */
export function readClaims() {
  return decodeClaims(getToken());
}

function decodeClaims(token) {
  if (!token) return null;
  try {
    const payload = token.split('.')[1];
    return JSON.parse(atob(payload.replace(/-/g, '+').replace(/_/g, '/')));
  } catch {
    return null;
  }
}

// ─── Tabs of this origin share one sign-in ─────────────────────────────────
//
// The token lives in sessionStorage, which is per tab. A link opened with
// middle-click, Ctrl-click or "Open in new tab" starts with an empty one, so on
// its own it would land on the portal's sign-in. Instead a tab with no token
// asks the other open tabs of this same origin over a BroadcastChannel and waits
// briefly for answers. It takes the token only when every tab that answered
// holds the same person's; if two people are signed in in this browser, there is
// no telling whose tab opened this one, so it takes none and the portal asks.
//
// A BroadcastChannel reaches only pages of this exact origin and never leaves
// the browser. The token is never put in a URL, a log, or a message to another
// origin. Claims read from it stay display-only; the backend re-reads the
// account on every request.
//
// Signing out in any tab signs out every tab: it writes a time to localStorage
// (which fires a `storage` event in the others) and says so on the channel.
// getToken() drops a token received at or before that time, so a tab restored
// from the back/forward cache, which heard neither, cannot answer with it.

const shared = () => {
  try {
    return window.localStorage;
  } catch {
    return null; // blocked: the channel message still carries a sign-out
  }
};

function signedOutAt() {
  try { return Number(shared()?.getItem(SIGNED_OUT_KEY)) || 0; } catch { return 0; }
}

function receivedAt() {
  try { return Number(store()?.getItem(RECEIVED_AT_KEY)) || 0; } catch { return 0; }
}

function actingHospital() {
  try { return store()?.getItem(ACTING_HOSPITAL_KEY) || ''; } catch { return ''; }
}

function storeToken(token, at) {
  try {
    store()?.setItem(STORAGE_KEY, token);
    store()?.setItem(RECEIVED_AT_KEY, String(at));
  } catch { /* storage full or blocked: this tab simply has no session */ }
}

function openChannel() {
  if (channel) return channel;
  if (typeof BroadcastChannel === 'undefined') return null;
  try {
    channel = new BroadcastChannel(CHANNEL_NAME);
  } catch {
    return null; // unsupported here: the tab behaves as it did before
  }
  channel.onmessage = (event) => onTabMessage(event.data);
  return channel;
}

function onTabMessage(msg) {
  if (!msg || typeof msg !== 'object') return;
  if (msg.type === 'signout') { followSignOut(); return; }
  if (msg.type !== 'token-request' || typeof msg.id !== 'string' || signingOut) return;
  const token = getToken();                 // null once signed out elsewhere
  const claims = decodeClaims(token);
  if (!token || !claims || isExpired(claims)) return;   // never hand over a dead token
  channel?.postMessage({
    type: 'token-reply', id: msg.id, token, at: receivedAt(), hospital: actingHospital(),
  });
}

/** This tab is signing out: tell every other tab, before navigating away. */
function announceSignOut() {
  signingOut = true;
  try { shared()?.setItem(SIGNED_OUT_KEY, String(Date.now())); } catch { /* blocked: the channel message still goes */ }
  try { openChannel()?.postMessage({ type: 'signout' }); } catch { /* no channel: the stored time still applies */ }
}

/** True once this tab is leaving signed out (it signed out, or followed another tab). */
export function isSigningOut() { return signingOut; }

/** Another tab signed out: leave too. Does not announce - that tab already did. */
function followSignOut() {
  if (signingOut) return;
  startLeaving();             // the screen is up; later 401s and clicks are ignored
  signingOut = true;
  clearToken();
  // `#signout` so the portal drops the copy it may keep for this tab. No chain:
  // the tab that signed out already ended the sign-in on the server.
  leaveSignedOut();
}

/**
 * Called once before render (not on a sign-out hop). From then on this tab
 * answers a new tab that asks for the token, and follows a sign-out made in any
 * other tab of this app.
 */
export function initTabSession() {
  openChannel();
  window.addEventListener('storage', (event) => {
    if (event.key === SIGNED_OUT_KEY && event.newValue) followSignOut();
  });
  // Back/forward cache, or a tab the browser froze: neither hears anything while
  // asleep. On waking, a token signed out meanwhile is already gone (getToken
  // checks the sign-out time) - make that visible instead of a live-looking page.
  const recheck = () => { if (seenToken && !signingOut && !getToken()) followSignOut(); };
  window.addEventListener('pageshow', (event) => { if (event.persisted) recheck(); });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') recheck();
  });
}

/**
 * A tab with no token asks the other open tabs of this app for theirs. After the
 * first usable answer it listens a moment longer (HANDOFF_SETTLE_MS, never past
 * HANDOFF_WAIT_MS in all), then resolves true once a valid, unexpired token has
 * been stored for this tab. It resolves false with no usable answer, with
 * answers from more than one person, after a sign-out, or straight away when the
 * browser has no BroadcastChannel. The caller then decides as before.
 */
export function requestTokenFromOtherTabs() {
  return new Promise((resolve) => {
    const ch = openChannel();
    if (!ch || signingOut) { resolve(false); return; }
    const id = Array.from(crypto.getRandomValues(new Uint32Array(2)), (n) => n.toString(36)).join('-');
    const replies = [];                     // usable answers, first to arrive first
    let done = false;
    let timer;
    let settleTimer;
    const finish = (got) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      clearTimeout(settleTimer);
      ch.removeEventListener('message', onReply);
      resolve(got);
    };
    const settle = () => {
      if (done) return;
      if (signingOut || replies.length === 0) { finish(false); return; }
      // More than one person signed in in this browser: we cannot tell whose tab
      // opened this one, so take no token. The tab goes to the portal to sign in.
      const sub = replies[0].claims.sub;
      if (replies.some((r) => r.claims.sub !== sub)) { finish(false); return; }
      const first = replies[0];
      storeToken(first.token, first.at);    // that tab's time, so a later sign-out still applies
      if (first.hospital && !actingHospital()) {
        try { store()?.setItem(ACTING_HOSPITAL_KEY, first.hospital); } catch { /* the picker starts on All hospitals */ }
      }
      finish(true);
    };
    const onReply = (event) => {
      const msg = event.data;
      if (!msg || msg.type !== 'token-reply' || msg.id !== id || typeof msg.token !== 'string') return;
      if (signingOut) { finish(false); return; }
      const claims = decodeClaims(msg.token);
      const at = Number(msg.at) || 0;
      const out = signedOutAt();
      // Unusable - expired, or signed out since that tab got it: ignore it.
      if (!claims || isExpired(claims) || (out && out >= at)) return;
      replies.push({
        token: msg.token, claims, at,
        hospital: typeof msg.hospital === 'string' ? msg.hospital : '',
      });
      if (replies.length === 1) settleTimer = setTimeout(settle, HANDOFF_SETTLE_MS);
    };
    ch.addEventListener('message', onReply);
    timer = setTimeout(settle, HANDOFF_WAIT_MS);
    ch.postMessage({ type: 'token-request', id });
  });
}
