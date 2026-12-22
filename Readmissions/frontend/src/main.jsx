import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles/preventra-tokens.css'
import './index.css'
import App from './App.jsx'
import { captureTokenFromUrl, getToken, initTabSession, isSigningOut, receiveSignout,
         requestTokenFromOtherTabs, requireSession } from './api/auth'
// Before anything renders: if the portal redirected here with a token in the
// URL fragment, store it and strip it from the address bar. Runs once, and is
// a no-op when the dashboard is opened directly.
captureTokenFromUrl()

// Then, if there is no usable session and a portal is configured, leave for it
// without rendering. Mounting the app first would flash a dashboard at someone
// who has just signed out, which reads as the sign-out having failed.
function mount() {
  if (requireSession()) return
  createRoot(document.getElementById('root')).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}

if (!receiveSignout()) {
  // From here this tab answers a new tab asking for the token, and follows a
  // sign-out made in any other tab of this app.
  initTabSession()
  // "Open in new tab" starts with empty sessionStorage: ask the open tabs for
  // the token (a short, bounded wait) before deciding nobody is signed in.
  if (getToken()) mount()
  // A sign-out that arrives during the wait means this tab is already leaving.
  else requestTokenFromOtherTabs().then(() => { if (!isSigningOut()) mount() })
}
