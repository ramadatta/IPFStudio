// Entry point for interactive pathway diagrams. The caller fetches
// data/exports/overview/diagrams/<id>.json and passes the parsed spec in.
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { DiagramErrorBoundary } from "../ErrorBoundary";
import { PathwayDiagram } from "./PathwayDiagram";
import type { DiagramSpec } from "./types";

export type { DiagramSpec } from "./types";

/** Returns an unmount function; the router calls it before re-rendering the page. */
export function mountPathway(el: HTMLElement, spec: DiagramSpec): () => void {
  const root = createRoot(el);
  flushSync(() => root.render(<DiagramErrorBoundary><PathwayDiagram spec={spec} /></DiagramErrorBoundary>));  // sync, so anchor scrolling lands right
  return () => root.unmount();
}
