// Mirrors the parts of schema/models.py (SCHEMA_VERSION 1.3.0) the site reads.
// The authoritative definition is the Pydantic model; data/exports is validated against it.

export type Status = "verified" | "unverified" | "failed" | "conflicting";
export type EvidenceClass =
  | "rna_expression" | "protein_in_tissue" | "spatial" | "inferred_signalling"
  | "perturbation_ex_vivo" | "perturbation_in_vivo" | "genetic_association" | "clinical_outcome";
export type Species = "human" | "mouse" | "rat" | "in_vitro_human" | "other";

export interface Entity { type: string; id: string; label: string; source_label: string | null }
export interface ModelRef { provider: string; id: string; family: string }
export interface CohortArm { label: string; role: string; n_subjects: number | null; n_samples: number | null }

export interface Source {
  pmid: string | null; pmcid: string | null; doi: string | null; url: string | null;
  journal: string | null; publisher: string | null; year: number | null; published_on: string | null;
  first_author: string | null; figure: string | null; retracted: boolean;
  raw_cache_path: string | null; content_sha256: string | null;
  capture_method: string | null; captured_on: string | null;
}

export interface Provenance {
  funding_statement: string | null; funders: string[]; author_coi: string | null;
  sponsor_affiliated: boolean | null; peer_reviewed: boolean | null;
}

export interface Claim {
  schema_version: string;
  claim_id: string;
  statement: string;
  entities: Entity[];
  relation: string;
  direction: string;
  evidence_class: EvidenceClass;
  species: Species;
  system: string | null;
  cohort_n: { arms: CohortArm[]; n_cells: number | null } | null;
  dataset_accession: string[];
  assay: string | null;
  comparator: string | null;
  result: string | null;
  limitation: string | null;
  provenance: Provenance | null;
  source: Source;
  source_access: string;
  found_via: string | null;
  supporting_quote: string | null;
  verification_status: Status;
  verification_reason: string | null;
  verified_on: string | null;
  extraction_run_id: string | null;
  verification_run_id: string | null;
  extraction_model: ModelRef | null;
  verification_model: ModelRef | null;
  supporting_quote_chunk: string | null;
  verification_chunks: string[];
  contested: { summary: string; disputing_sources: string[] } | null;
}

export interface Meta {
  generated_on: string;
  schema_version: string;
  n_claims: number;
  status_counts: Partial<Record<Status, number>>;
  n_sources: number;
  sources: Record<string, number>;
  extraction_runs: string[];
  verification_runs: string[];
}
