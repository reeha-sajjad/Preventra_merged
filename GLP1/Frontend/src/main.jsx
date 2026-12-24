import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles/preventra-tokens.css'
import './index.css'
import App from './App.jsx'
import { receiveSignout } from './context/AuthContext'
import { captureTokenFromUrl, getToken, initTabSession, isSigningOut,
         requestTokenFromOtherTabs } from './context/tabSession'

function mount() {
  createRoot(document.getElementById('root')).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}

// A sign-out relay hop only passes through here to clear this app's token.
// Rendering during it would flash the loading screen at someone who is signing
// out, so skip mounting entirely - the same as Readmissions' main.jsx.
if (!receiveSignout()) {
  // A portal or app-switcher hand-off: becomes this tab's sign-in.
  captureTokenFromUrl()
  // From here this tab answers a new tab asking for the token, and follows a
  // sign-out made in any other GLP-1 tab.
  initTabSession()
  if (!isSigningOut()) {
    if (getToken()) mount()
    // A new tab: ask the open tabs (a short, bounded wait). None answer: the
    // latest sign-in. Two people signed in: neither.
    else requestTokenFromOtherTabs().then(() => { if (!isSigningOut()) mount() })
  }
}
