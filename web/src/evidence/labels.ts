import type { EvidenceClass, Species, Status } from "./types";

export const STATUS: Record<Status, { label: string; icon: string; help: string }> = {
  verified: {
    label: "Verified", icon: "✓",
    help: "A second model from a different family re-read the cached source without seeing the extraction, and its own verbatim quote supports the claim.",
  },
  conflicting: {
    label: "Conflicting", icon: "!",
    help: "The verifier found the source contradicts the claim, supports it only partly, or disagrees on species or direction.",
  },
  failed: {
    label: "Failed", icon: "✕",
    help: "The verifier found that the source does not report this, or only cites it from other work.",
  },
  unverified: {
    label: "Unverified", icon: "?",
    help: "The check could not be completed (for example, no verifier quote matched the source). Not evidence either way.",
  },
};

export const STATUS_ORDER: Status[] = ["verified", "conflicting", "failed", "unverified"];

// Assayed classes vs inferred: CLAUDE.md requires different styling for inferred signalling.
export const EVIDENCE: Record<EvidenceClass, { label: string; inferred: boolean }> = {
  rna_expression: { label: "RNA expression", inferred: false },
  protein_in_tissue: { label: "Protein in tissue", inferred: false },
  spatial: { label: "Spatial", inferred: false },
  inferred_signalling: { label: "Inferred signalling (not assayed)", inferred: true },
  perturbation_ex_vivo: { label: "Perturbation, ex vivo", inferred: false },
  perturbation_in_vivo: { label: "Perturbation, in vivo", inferred: false },
  genetic_association: { label: "Genetic association", inferred: false },
  clinical_outcome: { label: "Clinical outcome", inferred: false },
};

export const SPECIES: Record<Species, string> = {
  human: "Human",
  mouse: "Mouse",
  rat: "Rat",
  in_vitro_human: "Human cells, in vitro",
  other: "Other",
};

export const ACCESS: Record<string, string> = {
  full_text_oa: "Open-access full text",
  abstract_only: "Abstract only",
  preprint: "Preprint (not peer reviewed)",
  press_release: "Press release",
};
