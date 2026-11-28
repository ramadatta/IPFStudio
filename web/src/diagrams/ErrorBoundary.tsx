// Keeps a diagram failure from blanking the page: shows a short message instead.
import { Component, type ReactNode } from "react";

export class DiagramErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(err: unknown) { console.error("diagram error", err); }
  render() {
    if (this.state.failed) {
      return <p className="diagram-error">This diagram hit an error. <a href="" onClick={(e) => { e.preventDefault(); location.reload(); }}>Reload the page</a>; the cards below have the same content.</p>;
    }
    return this.props.children;
  }
}
