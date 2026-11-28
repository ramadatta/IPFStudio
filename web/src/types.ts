// Shape of data/exports/overview/*.json, written by pipeline/overview.py.

export interface Evidence { pmid: string; quote: string }
export interface Para { text: string; evidence: Evidence[] }
export interface AtlasLabel { pmid: string; label: string }

export interface Item {
  id: string;
  name: string;
  group?: string;
  species: string;
  summary: string;
  location?: string;
  changes_in_ipf?: string;
  related_healthy?: string[];
  markers: string[];
  key_genes?: string[];
  drugs?: string[];
  species_basis?: "human" | "human_cells_in_vitro" | "mouse" | "human_and_mouse" | "mixed_species" | "not_stated";
  atlas_labels: AtlasLabel[];
  aliases?: string[];
  drug_class?: string;
  target?: string;
  pathways?: string[];
  outcome?: string;
  status_in_sources?: string;
  registry?: Registry;
  registry_flags?: string[];
  placement_note?: string;
  sender?: string;
  receiver?: string;
  ligand?: string;
  receptor?: string;
  lr_basis?: "inferred" | "assayed" | "inferred_and_assayed" | "review_statement";
  links?: { kind: "cell" | "drug" | "pathway"; page: string; id: string; label: string }[];
  mentioned_on?: { page: string; id: string; label: string; section: string }[];
  naming_note?: string;
  figures?: Figure[];
  uncertainty?: string;
  evidence: Evidence[];
}

export interface Figure {
  src: string; thumb: string; width: number; height: number; thumb_width: number; thumb_height: number;
  label: string; caption: string; pmid: string; pmcid: string | null; credit: string; licence: string;
  licence_url: string | null; species: string; parts: number;
}

export interface Trial {
  nct: string; title: string | null; status: string | null; why_stopped: string | null; phases: string[];
  enrollment: number | null; start: string | null; primary_completion: string | null; last_update: string | null;
  sponsor: string | null; has_results: boolean | null;
}
export interface Registry { terms: string[]; retrieved_on: string | null; not_fetched: string[]; n_trials: number; trials: Trial[] }

export interface Section { id: string; title: string; intro?: Para[]; items: Item[] }

export interface SourceMeta {
  pmid: string;
  pmcid: string | null;
  doi: string | null;
  title: string | null;
  first_author: string | null;
  journal: string | null;
  year: number | null;
  pub_types: string[];
}

export interface Page {
  id: string;
  topic: string;
  title: string;
  intro: Para[];
  sections: Section[];
  sources: SourceMeta[];
  generated_on: string;
}

export type GeneIndex = Record<string, { page: string; id: string; label: string; role: string }[]>;

export interface Index {
  generated_on: string;
  pages: { id: string; title: string; n_items: number; n_sources: number }[];
  skipped: Record<string, string>;
  diagrams?: { id: string; page: string; section: string; title: string }[];
}
