import { Component } from 'react';

/**
 * Keeps one page's crash inside the page. Without it, an error while a page first renders unmounts the
 * whole app (blank screen, sidebar gone) until a manual refresh. Here the page is quietly re-mounted once,
 * which is what the refresh used to do; only a second failure shows a message. The error goes to the
 * browser console as "[page-crash]" so it can be found and fixed. AppShell keys this by route, so moving
 * to another page always starts clean.
 */
export class PageBoundary extends Component {
  state = { error: null, retried: false };

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    console.error('[page-crash]', error, info?.componentStack);
    // Where it broke: the first component named in React's stack, shown in the fallback so a screenshot is enough.
    const where = (info?.componentStack || '').split('\n').map((l) => l.trim()).find((l) => l.startsWith('at '));
    this.detail = `${error?.message || error}${where ? ` · ${where}` : ''}`;
  }

  componentDidUpdate() {
    if (this.state.error && !this.state.retried) {
      this.timer = setTimeout(() => this.setState({ error: null, retried: true }), 150);
    }
  }

  componentWillUnmount() {
    clearTimeout(this.timer);
  }

  render() {
    if (this.state.error && this.state.retried) {
      return (
        <div className="card p-6 text-center max-w-lg mx-auto mt-10">
          <div className="text-sm font-semibold text-gray-800 mb-1">This page didn’t load</div>
          <div className="text-sm text-gray-500 mb-4">Please try again.</div>
          {this.detail && <div className="text-[11px] text-gray-400 mb-4 break-words font-mono">{this.detail}</div>}
          <button type="button" onClick={() => window.location.reload()}
                  className="text-sm font-medium px-4 py-2 rounded-lg text-white"
                  style={{ background: 'var(--p-ink)' }}>
            Reload page
          </button>
        </div>
      );
    }
    if (this.state.error) return null;          // the brief moment before the automatic retry
    return this.props.children;
  }
}
