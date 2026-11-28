// Shape of data/exports/overview/diagrams/<id>.json, written by pipeline/diagrams.py.
// Every edge carries verbatim quotes from cached sources; the pipeline check guarantees both
// endpoints are named in at least one of them.

export type NodeKind = "gene" | "protein" | "cell" | "drug" | "process" | "factor";
export type Relation = "activates" | "inhibits" | "binds" | "secretes" | "differentiates_into" | "produces" | "leads_to" | "reduces" | "recruits";
export type Basis = "inferred" | "assayed" | "review_statement";
export type Species = "human" | "mouse" | "rat" | "human_cells_in_vitro" | "mouse_cells_in_vitro" | "human_and_mouse" | "not_stated";
export type DrugStatus = "approved" | "pipeline" | "failed";

export interface DiagramLane { id: string; label: string }

export interface DiagramNode {
  id: string;
  kind: NodeKind;
  label: string;
  terms?: string[];
  lane: string;
  x: number;
  y: number;
  card?: { page: string; id: string };
  gene?: string;
  status?: DrugStatus | string | null; // drug nodes: section id of the drug card (added on export)
}

export interface DiagramEvidence { pmid: string; quote: string }

export interface DiagramEdge {
  id: string;
  from: string;
  to: string;
  relation: Relation;
  basis: Basis;
  species: Species;
  step?: number;
  evidence: DiagramEvidence[];
}

export interface DiagramSourceMeta {
  pmid: string;
  pmcid: string | null;
  doi: string | null;
  title: string | null;
  first_author: string | null;
  journal: string | null;
  year: number | null;
  pub_types?: string[];
  funding?: { label: string; text: string }[]; // verbatim funding / competing-interest statements
}

export interface DiagramIndexEntry { id: string; page: string; section: string; title: string }

export interface DiagramSpec {
  id: string;
  title: string;
  page: string;
  section: string;
  sources: string[];
  lanes: DiagramLane[];
  nodes: DiagramNode[];
  edges: DiagramEdge[];
  source_meta?: DiagramSourceMeta[];
}
