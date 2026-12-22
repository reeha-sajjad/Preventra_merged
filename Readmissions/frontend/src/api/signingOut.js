// TWIN FILE - the same file lives at Readmissions/frontend/src/api/signingOut.js
// and GLP1/Frontend/src/context/signingOut.js. Edit both together (cmp them).
// Its styles are `.p-signing-out` in styles/preventra-tokens.css, also a twin.
//
// The "Signing out..." screen both apps show between clicking Sign out and
// landing on the portal's front page. Plain DOM rather than a React component
// on purpose: it is called from plain functions and from 401 handlers, and a
// React state change there would re-render the app into a competing navigation
// (GLP-1's RedirectToPortal did exactly that). The overlay covers the page and
// stays up until the browser navigates away.

export const SIGN_OUT_MIN_MS = 1000;   // never flash: the screen shows at least this long
export const LOGOUT_CAP_MS = 3000;     // never hang: a slow auth service is not waited on longer

let leaving = false;

/** Shows the overlay and claims the navigation. True only for the first caller;
 *  a second click or the 401s of requests still in flight get false. */
export function startLeaving() {
  if (leaving) return false;
  leaving = true;
  showSigningOut();
  return true;
}

export function showSigningOut() {
  if (typeof document === 'undefined' || !document.body || document.getElementById('p-signing-out')) return;
  const overlay = document.createElement('div');
  overlay.id = 'p-signing-out';
  overlay.className = 'p-signing-out';
  overlay.setAttribute('role', 'status');
  overlay.setAttribute('aria-live', 'assertive');
  const mark = document.createElement('img');
  mark.src = '/logo-mark.png';
  mark.alt = '';
  mark.className = 'p-signing-out-mark';
  const ring = document.createElement('span');
  ring.className = 'p-signing-out-ring';
  ring.setAttribute('aria-hidden', 'true');
  const text = document.createElement('p');
  text.className = 'p-signing-out-text';
  text.textContent = 'Signing out…';
  overlay.append(mark, ring, text);
  document.body.appendChild(overlay);
  try { document.getElementById('root')?.setAttribute('inert', ''); } catch { /* the overlay still covers it */ }
  try { document.activeElement?.blur?.(); } catch { /* nothing focused */ }
}

export const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** POST /auth/logout with this token. Never rejects, never waits past capMs.
 *  Resolves true when that sign-in is known to be unusable now: the service ended
 *  it (res.ok) or said 401 (already ended, expired or invalid - nothing left to
 *  end). False for anything else: another status, a network error, the cap
 *  firing, or no url/token. The caller then falls back to the sign-out relay so
 *  the other app's stored copy is still cleared. */
export function endOnServer(url, token, capMs = LOGOUT_CAP_MS) {
  if (!url || !token) return Promise.resolve(false);
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  let call;
  try {
    call = fetch(url, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      signal: controller?.signal,
    }).then((res) => !!res && (res.ok || res.status === 401), () => false);
  } catch {
    return Promise.resolve(false);   // a synchronous throw must not hang the sign-out
  }
  return Promise.race([call, pause(capMs).then(() => false)]).finally(() => controller?.abort());
}
