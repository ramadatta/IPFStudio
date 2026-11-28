// Entry point for the healthy-lung tissue schematic. The caller fetches the page JSON and
// data/overview/tissue-layout.json and passes both in.
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { DiagramErrorBoundary } from "../ErrorBoundary";
import type { Page } from "../../types";
import type { TissueLayout } from "./types";
import { TissueDiagram } from "./TissueDiagram";

export type { TissueLayout, TissueZone } from "./types";

/** Returns an unmount function; the router calls it before re-rendering the page. */
export function mountTissue(el: HTMLElement, page: Page, layout: TissueLayout): () => void {
  const root = createRoot(el);
  // synchronous, so the router scrolls to a card after the diagram has taken its space
  flushSync(() => root.render(<DiagramErrorBoundary><TissueDiagram page={page} layout={layout} /></DiagramErrorBoundary>));
  return () => root.unmount();
}
