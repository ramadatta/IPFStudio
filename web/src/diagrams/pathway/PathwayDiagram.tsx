// Interactive pathway diagram (React Flow) plus a plain ordered list of its steps.
// Layout is fixed from the spec's x/y (no auto layout). Edge style encodes the evidence basis
// (assayed solid, inferred dashed, review statement dotted) so an inferred link never looks
// like an assayed one; the arrowhead encodes the relation (inhibits = flat bar).
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import {
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  getBezierPath,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/base.css";
import "./pathway.css";
import type {
  Basis, DiagramEdge, DiagramNode, DiagramSourceMeta, DiagramSpec, Relation, Species,
} from "./types";

const NODE_W = 160;
const NODE_H = 52;
const LANE_H = 140;
const LANE_PAD_X = 70;

export const BASIS_LABEL: Record<Basis, string> = {
  assayed: "Shown by experiment",
  inferred: "Inferred from expression data",
  review_statement: "Stated by a review (how it was shown not given)",
};
const BASIS_SHORT: Record<Basis, string> = {
  assayed: "assayed",
  inferred: "inferred",
  review_statement: "review statement",
};
export const SPECIES_LABEL: Record<Species, string> = {
  human: "Human",
  mouse: "Mouse",
  rat: "Rat",
  human_cells_in_vitro: "Human cells in vitro",
  mouse_cells_in_vitro: "Mouse cells in vitro",
  human_and_mouse: "Human and mouse",
  not_stated: "Species not stated in the quote",
};
const SPECIES_BADGE: Partial<Record<Species, string>> = {
  mouse: "mouse",
  rat: "rat",
  human_cells_in_vitro: "human cells, in vitro",
  mouse_cells_in_vitro: "mouse cells, in vitro",
  human_and_mouse: "human + mouse",
};
const RELATION_VERB: Record<Relation, string> = {
  activates: "activates",
  inhibits: "inhibits",
  binds: "binds",
  secretes: "secretes",
  differentiates_into: "differentiates into",
  produces: "produces",
  leads_to: "leads to",
  reduces: "reduces",
  recruits: "recruits",
};
const STATUS_SHORT: Record<string, string> = { approved: "approved", pipeline: "in development", failed: "failed" };
const STATUS_LABEL: Record<string, string> = {
  approved: "Approved for IPF",
  pipeline: "In development",
  failed: "Failed or discontinued in IPF",
};
// edges counted as human evidence by the "Human evidence only" toggle
const HUMAN: ReadonlySet<Species> = new Set<Species>(["human", "human_cells_in_vitro", "human_and_mouse"]);

const pubmed = (pmid: string) => `https://pubmed.ncbi.nlm.nih.gov/${pmid}/`;
const pmc = (pmcid: string) => `https://pmc.ncbi.nlm.nih.gov/articles/${pmcid}/`;

function nodeHref(n: DiagramNode): string | null {
  if (n.card) return `#/${n.card.page}/${n.card.id}`;
  if (n.gene) return `#/markers?gene=${encodeURIComponent(n.gene)}`;
  return null;
}

function credit(m: DiagramSourceMeta | undefined, pmid: string): string {
  if (!m) return `PMID ${pmid}`;
  return [m.first_author, m.year, m.journal].filter(Boolean).join(" ") || `PMID ${pmid}`;
}

// ---------------------------------------------------------------- nodes

type PwNodeData = { node: DiagramNode; dimmed: boolean };
type LaneNodeData = { label: string; width: number; alt: boolean };
type PwNode = Node<PwNodeData, "pw">;
type LaneNode = Node<LaneNodeData, "lane">;

const SIDES: [Position, string][] = [
  [Position.Top, "top"], [Position.Bottom, "bottom"], [Position.Left, "left"], [Position.Right, "right"],
];

function PwNodeView({ data }: NodeProps<PwNode>) {
  const n = data.node;
  const href = nodeHref(n);
  const title = n.kind === "drug" && n.status ? `${n.label}: ${STATUS_LABEL[n.status] ?? n.status}` : n.label;
  const label = n.kind === "gene" ? <code>{n.label}</code> : n.label;
  return (
    <div
      className={`pw-node pw-${n.kind}${n.kind === "drug" ? ` pw-status-${n.status ?? "unknown"}` : ""}${data.dimmed ? " pw-dim" : ""}`}
      style={{ width: NODE_W, height: NODE_H }}
      title={href ? `${title} (open its card)` : title}
    >
      {SIDES.map(([pos, id]) => (
        <span key={id}>
          <Handle type="source" id={`s-${id}`} position={pos} isConnectable={false} className="pw-handle" />
          <Handle type="target" id={`t-${id}`} position={pos} isConnectable={false} className="pw-handle" />
        </span>
      ))}
      {href ? <a className="pw-node-link nodrag nopan" href={href}>{label}</a> : <span>{label}</span>}
      {n.kind === "drug" && n.status ? <span className="pw-drug-status">{STATUS_SHORT[n.status] ?? n.status}</span> : null}
    </div>
  );
}

function LaneView({ data }: NodeProps<LaneNode>) {
  return (
    <div className={`pw-lane${data.alt ? " pw-lane-alt" : ""}`} style={{ width: data.width, height: LANE_H }}>
      <span className="pw-lane-label">{data.label}</span>
    </div>
  );
}

// ---------------------------------------------------------------- edges

type PwEdgeData = { edge: DiagramEdge; hovered: boolean; isSelected: boolean; markerArrow: string; markerBar: string };
type PwEdge = Edge<PwEdgeData, "pw">;

function PwEdgeView(props: EdgeProps<PwEdge>) {
  const { id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data } = props;
  const [path, lx, ly] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  if (!data) return null;
  const selected = data.isSelected;
  const e = data.edge;
  const badge = SPECIES_BADGE[e.species];
  const marker = e.relation === "inhibits" || e.relation === "reduces" ? data.markerBar : data.markerArrow;
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={`url(#${marker})`}
        className={`pw-edge pw-basis-${e.basis}${selected ? " pw-edge-selected" : ""}`}
        interactionWidth={18}
      />
      <EdgeLabelRenderer>
        <div className="pw-edge-labels nodrag nopan" style={{ transform: `translate(-50%, -50%) translate(${lx}px, ${ly}px)` }}>
          {data.hovered || selected ? (
            <span className="pw-edge-hover">{RELATION_VERB[e.relation]} · {BASIS_SHORT[e.basis]}</span>
          ) : null}
          {badge ? <span className="pw-species-badge">{badge}</span> : null}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

const nodeTypes = { pw: PwNodeView, lane: LaneView };
const edgeTypes = { pw: PwEdgeView };

function handles(a: DiagramNode, b: DiagramNode): { sourceHandle: string; targetHandle: string } {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  if (Math.abs(dy) >= NODE_H) {
    return dy > 0 ? { sourceHandle: "s-bottom", targetHandle: "t-top" } : { sourceHandle: "s-top", targetHandle: "t-bottom" };
  }
  return dx > 0 ? { sourceHandle: "s-right", targetHandle: "t-left" } : { sourceHandle: "s-left", targetHandle: "t-right" };
}

// ---------------------------------------------------------------- legend, panel, list

function Legend({ arrow, bar }: { arrow: string; bar: string }) {
  const line = (basis: Basis) => (
    <svg width="46" height="12" aria-hidden="true">
      <line x1="2" y1="6" x2="36" y2="6" className={`pw-edge pw-basis-${basis}`} markerEnd={`url(#${arrow})`} />
    </svg>
  );
  return (
    <div className="pw-legend" aria-label="Legend">
      <span className="pw-legend-item">{line("assayed")} Shown by experiment</span>
      <span className="pw-legend-item">{line("inferred")} Inferred from expression data</span>
      <span className="pw-legend-item">{line("review_statement")} Stated by a review</span>
      <span className="pw-legend-item">
        <svg width="46" height="12" aria-hidden="true">
          <line x1="2" y1="6" x2="36" y2="6" className="pw-edge pw-basis-assayed" markerEnd={`url(#${bar})`} />
        </svg>
        Inhibits
      </span>
      <span className="pw-legend-item"><span className="pw-species-badge">mouse</span> Non-human evidence</span>
    </div>
  );
}

function DrugKey() {
  return (
    <div className="pw-legend" aria-label="Drug status">
      {(["approved", "pipeline", "failed"] as const).map((s) => (
        <span key={s} className="pw-legend-item"><span className={`pw-swatch pw-status-${s}`} /> {STATUS_LABEL[s]}</span>
      ))}
    </div>
  );
}

function Quotes({ edge, meta }: { edge: DiagramEdge; meta: Map<string, DiagramSourceMeta> }) {
  return (
    <ul className="pw-quotes">
      {edge.evidence.map((ev, i) => {
        const m = meta.get(ev.pmid);
        return (
          <li key={i}>
            <blockquote>“{ev.quote}”</blockquote>
            <p className="pw-credit">
              {credit(m, ev.pmid)}
              {" · "}<a href={pubmed(ev.pmid)} target="_blank" rel="noopener">PubMed</a>
              {m?.pmcid ? <>{" · "}<a href={pmc(m.pmcid)} target="_blank" rel="noopener">PMC</a></> : null}
            </p>
          </li>
        );
      })}
    </ul>
  );
}

/** Who paid for the work behind an arrow: statements copied verbatim from each source paper. */
function Funding({ edge, meta }: { edge: DiagramEdge; meta: Map<string, DiagramSourceMeta> }) {
  const pmids = [...new Set(edge.evidence.map((e) => e.pmid))];
  return (
    <details className="pw-funding">
      <summary>Funding and competing interests, as the paper states them</summary>
      {pmids.map((p) => {
        const m = meta.get(p);
        return (
          <div key={p}>
            <p className="pw-credit">{credit(m, p)}</p>
            {m?.funding?.length
              ? m.funding.map((f, i) => <p key={i} className="pw-funding-text"><strong>{f.label}:</strong> {f.text}</p>)
              : <p className="pw-muted">No funding statement found in the cached text.</p>}
          </div>
        );
      })}
    </details>
  );
}

function EndName({ n }: { n: DiagramNode | undefined }) {
  if (!n) return null;
  return n.kind === "gene" ? <code className="gene">{n.label}</code> : <strong>{n.label}</strong>;
}

function EdgePanel({ edge, nodes, meta, onClose }: {
  edge: DiagramEdge; nodes: Map<string, DiagramNode>; meta: Map<string, DiagramSourceMeta>; onClose: () => void;
}) {
  const ref = useRef<HTMLElement>(null);
  // keep the panel (and its close button) on screen when an arrow low in the map is clicked
  useEffect(() => { ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [edge.id]);
  return (
    <aside ref={ref} className="pw-panel" aria-live="polite" aria-label="Evidence for the selected arrow">
      <button type="button" className="pw-close" onClick={onClose} aria-label="Close evidence panel">×</button>
      <h4 className="pw-panel-title">
        <EndName n={nodes.get(edge.from)} /> {RELATION_VERB[edge.relation]} <EndName n={nodes.get(edge.to)} />
      </h4>
      <dl className="pw-facts">
        <dt>Evidence basis</dt><dd><span className={`pw-basis-tag pw-tag-${edge.basis}`}>{BASIS_LABEL[edge.basis]}</span></dd>
        <dt>Species</dt><dd>{SPECIES_LABEL[edge.species]}</dd>
        <dt>Relation</dt><dd>{RELATION_VERB[edge.relation]}</dd>
      </dl>
      <Quotes edge={edge} meta={meta} />
      <Funding edge={edge} meta={meta} />
    </aside>
  );
}

function StepList({ edges, nodes, meta }: {
  edges: DiagramEdge[]; nodes: Map<string, DiagramNode>; meta: Map<string, DiagramSourceMeta>;
}) {
  return (
    <ol className="pw-steps">
      {edges.map((e) => (
        <li key={e.id}>
          <span><EndName n={nodes.get(e.from)} /> {RELATION_VERB[e.relation]} <EndName n={nodes.get(e.to)} />.</span>{" "}
          <span className={`pw-basis-tag pw-tag-${e.basis}`}>{BASIS_SHORT[e.basis]}</span>{" "}
          <span className="pw-species-text">{SPECIES_LABEL[e.species]}</span>
          <details>
            <summary>Source quote{e.evidence.length > 1 ? "s" : ""}</summary>
            <Quotes edge={e} meta={meta} />
          </details>
        </li>
      ))}
    </ol>
  );
}

// ---------------------------------------------------------------- main

function Flow({ spec }: { spec: DiagramSpec }) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const markerArrow = `pw-arrow-${uid}`;
  const markerBar = `pw-bar-${uid}`;
  const [showDrugs, setShowDrugs] = useState(true);
  const [humanOnly, setHumanOnly] = useState(false);
  const [hovered, setHovered] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const { fitView } = useReactFlow();

  const hasDrugs = spec.nodes.some((n) => n.kind === "drug");
  const nodeById = useMemo(() => new Map(spec.nodes.map((n) => [n.id, n])), [spec]);
  const meta = useMemo(() => new Map((spec.source_meta ?? []).map((m) => [m.pmid, m])), [spec]);
  const isDrugEdge = useCallback(
    (e: DiagramEdge) => nodeById.get(e.from)?.kind === "drug" || nodeById.get(e.to)?.kind === "drug",
    [nodeById],
  );
  const edgeVisible = useCallback(
    (e: DiagramEdge) => (showDrugs || !isDrugEdge(e)) && (!humanOnly || HUMAN.has(e.species)),
    [showDrugs, humanOnly, isDrugEdge],
  );

  const visibleEdges = spec.edges.filter(edgeVisible);
  const touched = new Set(visibleEdges.flatMap((e) => [e.from, e.to]));

  const maxX = Math.max(...spec.nodes.map((n) => n.x)) + NODE_W + LANE_PAD_X;
  const laneNodes: LaneNode[] = spec.lanes.map((ln, i) => ({
    id: `lane:${ln.id}`,
    type: "lane",
    position: { x: -LANE_PAD_X, y: i * LANE_H },
    data: { label: ln.label, width: maxX + LANE_PAD_X, alt: i % 2 === 1 },
    draggable: false,
    selectable: false,
    focusable: false,
    zIndex: -1,
    hidden: ln.id === "drugs" && !showDrugs,
  }));
  const pwNodes: PwNode[] = spec.nodes.map((n) => ({
    id: n.id,
    type: "pw",
    position: { x: n.x, y: n.y },
    data: { node: n, dimmed: humanOnly && !touched.has(n.id) },
    draggable: false,
    selectable: false,
    hidden: n.kind === "drug" && !showDrugs,
    ariaLabel: n.label,
  }));
  const flowEdges: PwEdge[] = spec.edges.map((e) => {
    const a = nodeById.get(e.from)!;
    const b = nodeById.get(e.to)!;
    return {
      id: e.id,
      type: "pw",
      source: e.from,
      target: e.to,
      ...handles(a, b),
      data: { edge: e, hovered: hovered === e.id, isSelected: selected === e.id, markerArrow, markerBar },
      hidden: !edgeVisible(e),
      ariaLabel: `${a.label} ${RELATION_VERB[e.relation]} ${b.label}. ${BASIS_LABEL[e.basis]}. ${SPECIES_LABEL[e.species]}. Press Enter for the source quote.`,
    };
  });

  useEffect(() => {
    if (selected && !visibleEdges.some((e) => e.id === selected)) setSelected(null);
    const t = setTimeout(() => fitView({ padding: 0.06, duration: 200 }), 30);
    return () => clearTimeout(t);
  }, [showDrugs, humanOnly]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => { if (ev.key === "Escape") setSelected(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const steps = [...visibleEdges]
    .map((e, i) => ({ e, i }))
    .sort((p, q) => (p.e.step ?? Infinity) - (q.e.step ?? Infinity) || p.i - q.i)
    .map((p) => p.e);
  const selectedEdge = selected ? spec.edges.find((e) => e.id === selected) : undefined;

  return (
    <div className="pw-root">
      <svg className="pw-defs" aria-hidden="true" focusable="false">
        <defs>
          <marker id={markerArrow} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" className="pw-marker-fill" />
          </marker>
          <marker id={markerBar} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">
            <rect x="6" y="0" width="2.5" height="10" className="pw-marker-fill" />
          </marker>
        </defs>
      </svg>

      <div className="pw-toolbar">
        {hasDrugs ? <label><input type="checkbox" checked={showDrugs} onChange={(ev) => setShowDrugs(ev.target.checked)} /> Where drugs act</label> : null}
        <label><input type="checkbox" checked={humanOnly} onChange={(ev) => setHumanOnly(ev.target.checked)} /> Human evidence only <span className="pw-muted">(incl. human cells in vitro)</span></label>
      </div>
      <Legend arrow={markerArrow} bar={markerBar} />
      {showDrugs && hasDrugs ? <DrugKey /> : null}

      <div className={`pw-stage${selectedEdge ? " pw-has-panel" : ""}`}>
        <div className="pw-canvas" onKeyDown={(ev) => {
          // keyboard: Enter/Space on a focused arrow opens its evidence
          if (ev.key !== "Enter" && ev.key !== " ") return;
          const id = (ev.target as Element).closest?.(".react-flow__edge")?.getAttribute("data-id");
          if (id) { ev.preventDefault(); setSelected(id); }
        }}>
          <ReactFlow<PwNode | LaneNode, PwEdge>
            nodes={[...laneNodes, ...pwNodes]}
            edges={flowEdges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            fitView
            fitViewOptions={{ padding: 0.06 }}
            minZoom={0.2}
            maxZoom={2.5}
            zoomOnScroll={false}
            panOnScroll={false}
            preventScrolling={false}
            zoomOnDoubleClick={false}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable={false}
            edgesFocusable
            onEdgeClick={(_, e) => setSelected(e.id)}
            onPaneClick={() => setSelected(null)}
            onEdgeMouseEnter={(_, e) => setHovered(e.id)}
            onEdgeMouseLeave={() => setHovered(null)}
          >
            <Controls showInteractive={false} position="bottom-right" />
          </ReactFlow>
        </div>
        {selectedEdge ? (
          <EdgePanel edge={selectedEdge} nodes={nodeById} meta={meta} onClose={() => setSelected(null)} />
        ) : (
          <p className="pw-hint">Click an arrow to see the source quote behind it. Click a box to open its card.</p>
        )}
      </div>

      <h4 className="pw-steps-title">Steps in this diagram{humanOnly || !showDrugs ? " (filtered as above)" : ""}</h4>
      <StepList edges={steps} nodes={nodeById} meta={meta} />
    </div>
  );
}

export function PathwayDiagram({ spec }: { spec: DiagramSpec }) {
  return (
    <section className="pw" aria-label={spec.title}>
      <ReactFlowProvider>
        <Flow spec={spec} />
      </ReactFlowProvider>
    </section>
  );
}
