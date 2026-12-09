// Catches a crash while drawing a page, so the rest of the app keeps working and the
// user sees what happened instead of a blank screen. The error is logged to the console.
import { Component } from "react";

export default class ErrorBoundary extends Component {
  state = { error: null };

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    console.error("Page crashed:", error, info.componentStack);
  }

  componentDidUpdate(previous) {
    if (previous.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div role="alert" className="rounded-xl border border-line bg-danger-bg p-6 text-danger-ink">
        <p className="text-[15px] font-semibold">This page hit an unexpected error.</p>
        <p className="mt-1 text-[13px]">{String(this.state.error.message || this.state.error)}</p>
        <p className="mt-1 text-[13px]">Other pages still work. The browser console (F12) has the details.</p>
        <button type="button" onClick={() => window.location.reload()}
                className="mt-4 rounded-md border border-current px-3 py-1 text-[13px] font-medium">Reload page</button>
      </div>
    );
  }
}
