import React, { useCallback, useState } from 'react';
import { Outlet } from 'react-router-dom';
import Sidebar from './Sidebar';
import TopNav from './TopNav';
import Chatbot from './Chatbot';
import DemoBanner from './DemoBanner';
import { aiOn, useAiStatus } from '../hooks/useAiStatus';

export default function Layout() {
  const [navOpen, setNavOpen] = useState(false);
  // Stable identity: Sidebar closes itself on every navigation via an effect,
  // and a fresh function each render would re-fire that effect constantly.
  const closeNav = useCallback(() => setNavOpen(false), []);
  // The assistant only shows while a model may serve it (Settings -> AI).
  const ai = useAiStatus();

  return (
    <div className="flex h-dvh overflow-hidden" style={{ background: 'var(--p-canvas)' }}>
      <Sidebar open={navOpen} onClose={closeNav} />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopNav onMenuClick={() => setNavOpen(true)} />
        <DemoBanner />
        {/* relative: the one scroller is also the containing block, so an absolutely
            positioned element in a page (sr-only text) cannot escape it and scroll the window. */}
        <main className="relative w-full flex-1 overflow-y-auto">
          <Outlet />
        </main>
      </div>
      {aiOn(ai, 'chatbot') && <Chatbot />}
    </div>
  );
}