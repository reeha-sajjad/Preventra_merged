// Which sign-in each GLP-1 tab holds. Twin in spirit of the tab-session part of
// Readmissions/frontend/src/api/auth.js; fix a flaw in one, check the other.
//
// The sign-in is per tab (sessionStorage), so a doctor in one tab and a hospital
// admin in another do not overwrite each other. Requests, menus, Settings and
// the app switcher read only this tab's copy. localStorage keeps a copy of the
// latest sign-in, read only by a new tab that no open tab answers, so reopening
// the app after closing every tab still works.
//
// A new tab ("Open in new tab") asks the open tabs for theirs over a
// BroadcastChannel. It takes it only when every tab that answered holds the
// same person's; with two people signed in there is no telling whose tab opened
// this one, so it takes none and the portal asks. Log out in any tab signs out
// every GLP-1 tab, whoever it belongs to.
//
// The token is never put in a URL, a log, or a message to another origin.
// Claims read from it are display-only; the backend re-reads the account on
// every request.

import { startLeaving } from './signingOut';

export const TOKEN_KEY = 'glp1_token';
export const USER_KEY = 'glp1_user';
// When the stored token was received (ms). Compared with SIGNED_OUT_KEY below.
const RECEIVED_AT_KEY = 'glp1_token_at';
// localStorage: when someone last signed out here. A time, never a credential.
const SIGNED_OUT_KEY = 'preventra.glp1.signedOutAt';
const CHANNEL_NAME = 'preventra-glp1-session';
const HANDOFF_WAIT_MS = 400;     // how long a new tab waits for an open tab to answer
// After the first valid answer, how much longer to listen for answers from other tabs.
const HANDOFF_SETTLE_MS = 120;
// The superadmin's hospital picker choice (data/api.js). Per tab, like the token;
// a new tab opened from a signed-in one starts on the same hospital.
export const ACTING_HOSPITAL_KEY = 'glp1_acting_hospital';

// Portal is a different origin — leaving the app entirely requires a real
// browser navigation, not a React Router route change.
export const PORTAL_URL =
  import.meta.env.VITE_PORTAL_URL ?? 'https://portal-frontend-production-815a.up.railway.app';

let channel = null;        // this tab's BroadcastChannel, opened on first use
let signingOut = false;    // this tab is leaving signed out: never answer after that
let seenToken = false;     // this tab has held a token, so losing it means a sign-out

// Storage can be blocked (private mode): degrade, do not throw.
const tab = () => { try { return window.sessionStorage; } catch { return null; } };
const shared = () => { try { return window.localStorage; } catch { return null; } };
const read = (s, key) => { try { return s?.getItem(key) ?? null; } catch { return null; } };
const write = (s, key, value) => { try { s?.setItem(key, value); } catch { /* full or blocked */ } };
const remove = (s, ...keys) => { try { keys.forEach((k) => s?.removeItem(k)); } catch { /* blocked */ } };

/** Claims carried by a token, without verifying it. Display-only. */
export function decodeClaims(token) {
  if (!token) return null;
  try {
    return JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
  } catch {
    return null;
  }
}

const isExpired = (claims) => typeof claims?.exp === 'number' && claims.exp * 1000 <= Date.now();

/** The user object this app keeps, built from a token's claims. */
export function userFromClaims(claims) {
  if (!claims) return null;
  return {
    id:          claims.sub,
    email:       claims.email,
    role:        claims.role,
    status:      claims.status,
    hospital_id: claims.hospital_id,
    must_change_password: !!claims.must_change_password,
    app_access:  claims.app_access || [],
  };
}

const signedOutAt = () => Number(read(shared(), SIGNED_OUT_KEY)) || 0;
const receivedAt = () => Number(read(tab(), RECEIVED_AT_KEY)) || 0;

/** A sign-in received just now is newer than any sign-out recorded so far,
 *  even if the clock has been set back since. */
const now = () => Math.max(Date.now(), signedOutAt() + 1);

/** Make this the sign-in of this tab. */
function pin(token, user, at) {
  write(tab(), TOKEN_KEY, token);
  write(tab(), RECEIVED_AT_KEY, String(at));
  if (user) write(tab(), USER_KEY, JSON.stringify(user));
  else remove(tab(), USER_KEY);
}

const clearTab = () => remove(tab(), TOKEN_KEY, USER_KEY, RECEIVED_AT_KEY);

function writeLatest(token, user, at) {
  write(shared(), TOKEN_KEY, token);
  write(shared(), USER_KEY, JSON.stringify(user));
  write(shared(), RECEIVED_AT_KEY, String(at));
}

const clearLatest = () => remove(shared(), TOKEN_KEY, USER_KEY, RECEIVED_AT_KEY);

// Same token, or two tokens of one sign-in (`sid`).
function sameSignIn(a, b) {
  if (!a || !b) return false;
  if (a === b) return true;
  const sid = decodeClaims(a)?.sid;
  return !!sid && sid === decodeClaims(b)?.sid;
}

/**
 * Capture a token handed over on the URL fragment (the portal, or the app
 * switcher) and strip it from the address bar. Call once, before the app renders.
 */
export function captureTokenFromUrl() {
  const hash = window.location.hash || '';
  if (!hash.includes('token=')) return false;

  const token = new URLSearchParams(hash.replace(/^#/, '')).get('token');
  if (!token) return false;

  history.replaceState(null, '', window.location.pathname + window.location.search);
  const user = userFromClaims(decodeClaims(token));
  const at = now();
  pin(token, user, at);
  if (user) writeLatest(token, user, at);
  return true;
}

/** This tab's token, or null when it has none - or when someone signed out in
 *  another tab since this tab got it. */
export function getToken() {
  const token = read(tab(), TOKEN_KEY);
  if (!token) return null;
  const out = signedOutAt();
  if (out && out >= receivedAt()) { clearTab(); return null; }
  seenToken = true;
  return token;
}

export function getTabUser() {
  const token = getToken();
  if (!token) return null;
  const raw = read(tab(), USER_KEY);
  if (raw) {
    try {
      return JSON.parse(raw);
    } catch {
      remove(tab(), USER_KEY);
    }
  }
  return userFromClaims(decodeClaims(token));
}

/** A sign-in made in this tab (login / register). */
export function signInHere(token, user) {
  const at = now();
  pin(token, user, at);
  writeLatest(token, user, at);
}

/** A fresh token for this tab's sign-in (after a password change). The latest
 *  copy follows only if it was this one: never overwrite another person's. */
export function replaceTabToken(token) {
  if (!token) return;
  const old = read(tab(), TOKEN_KEY);
  write(tab(), TOKEN_KEY, token);
  if (old && read(shared(), TOKEN_KEY) === old) write(shared(), TOKEN_KEY, token);
}

/** Log out: every GLP-1 tab signs out with this one. Returns the token this tab
 *  held, which the auth service needs in order to end the sign-in. */
export function signOutAllTabs() {
  const token = getToken();
  // Only a tab that still holds a live token announces. One whose token is
  // already gone must not: that would stamp a newer time and end a sign-in made
  // since in another tab.
  if (signingOut) { /* already leaving: a sign-out was announced */ }
  else if (token) { announceSignOut(); clearLatest(); }
  else signingOut = true;
  clearTab();
  return token;
}

/** The API said 401: this tab's sign-in is dead. Does not announce - another tab
 *  may hold a newer one. A tab holding the same dead token gets its own 401. */
export function dropRefusedToken() {
  signingOut = true;          // never hand this dead token to a new tab
  const token = read(tab(), TOKEN_KEY);
  clearTab();
  if (sameSignIn(token, read(shared(), TOKEN_KEY))) clearLatest();
  return token;
}

/** A hop of the sign-out relay is a sign-out too: every open tab follows it. */
export function signOutFromRelay() {
  announceSignOut();
  clearTab();
  clearLatest();
}

/** True once this tab is leaving signed out (it signed out, or followed another tab). */
export function isSigningOut() { return signingOut; }

// `#signout` so the portal drops the copy it may keep for this tab. No chain:
// the tab that signed out already ended the sign-in on the server.
export function leaveSignedOut() {
  window.location.replace(`${String(PORTAL_URL).replace(/\/$/, '')}/#signout=1`);
}

/** This tab is signing out: tell every other tab, before navigating away. */
function announceSignOut() {
  signingOut = true;
  write(shared(), SIGNED_OUT_KEY, String(Date.now()));   // blocked: the channel message still goes
  try { openChannel()?.postMessage({ type: 'signout' }); } catch { /* no channel: the stored time still applies */ }
}

/** Another tab signed out: leave too. Does not announce - that tab already did. */
function followSignOut() {
  if (signingOut) return;
  signingOut = true;
  clearTab();
  if (!startLeaving()) return;
  leaveSignedOut();
}

function openChannel() {
  if (channel) return channel;
  if (typeof BroadcastChannel === 'undefined') return null;
  try {
    channel = new BroadcastChannel(CHANNEL_NAME);
  } catch {
    return null; // unsupported here: new tabs fall back to the latest sign-in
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
    type: 'token-reply', id: msg.id, token, at: receivedAt(),
    hospital: read(tab(), ACTING_HOSPITAL_KEY) || '',
  });
}

/**
 * Called once before render (not on a sign-out hop). From then on this tab
 * answers a new tab that asks for the token, and follows a sign-out made in any
 * other GLP-1 tab.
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
  // A tab reloaded after a sign-out it slept through leaves now.
  if (read(tab(), TOKEN_KEY) && !getToken()) followSignOut();
}

// No open tab answered: take the latest sign-in, unless it has expired or was
// signed out since.
function adoptLatest() {
  const token = read(shared(), TOKEN_KEY);
  if (!token) return false;
  const claims = decodeClaims(token);
  const at = Number(read(shared(), RECEIVED_AT_KEY)) || 0;
  const out = signedOutAt();
  if (!claims || isExpired(claims) || (out && out >= at)) {
    clearLatest();
    return false;
  }
  let user = null;
  try { user = JSON.parse(read(shared(), USER_KEY)); } catch { /* rebuilt from the claims */ }
  // A copy stored before this file existed has no time: it counts as received now.
  pin(token, user || userFromClaims(claims), at || Date.now());
  return true;
}

/**
 * A tab with no token asks the other open GLP-1 tabs for theirs. After the first
 * usable answer it listens a moment longer (HANDOFF_SETTLE_MS, never past
 * HANDOFF_WAIT_MS in all), then resolves true once a valid, unexpired token has
 * been stored for this tab. With no usable answer, or no BroadcastChannel, it
 * takes the latest sign-in. It resolves false with answers from more than one
 * person, after a sign-out, or when there is nothing to take.
 */
export function requestTokenFromOtherTabs() {
  return new Promise((resolve) => {
    const ch = openChannel();
    if (signingOut) { resolve(false); return; }
    if (!ch) { resolve(adoptLatest()); return; }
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
      if (signingOut) { finish(false); return; }
      if (replies.length === 0) { finish(adoptLatest()); return; }
      // More than one person signed in in this browser: we cannot tell whose tab
      // opened this one, so take no token. The tab goes to the portal to sign in.
      const sub = replies[0].claims.sub;
      if (replies.some((r) => r.claims.sub !== sub)) { finish(false); return; }
      const first = replies[0];
      // That tab's time, so a later sign-out still applies.
      pin(first.token, userFromClaims(first.claims), first.at);
      if (first.hospital && !read(tab(), ACTING_HOSPITAL_KEY)) {
        write(tab(), ACTING_HOSPITAL_KEY, first.hospital);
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
