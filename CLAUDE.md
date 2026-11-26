# IPF Studio

An interactive, literature-backed resource for idiopathic pulmonary fibrosis. Cell states,
mechanisms, gene signatures, cell–cell and ligand–receptor interactions, genetics,
therapeutics (including failures), and cross-organ fibrosis connections.

**Subtitle and north star: every claim traced to its source.**

The project's value is not coverage. It is that a sceptical reviewer can click any statement
and land on a primary source that actually says it. Anything that weakens that is a
regression, however good it looks.

---

## Non-negotiable rules

1. **Never write a citation from memory.** Every PMID, DOI, author list, year, journal, figure
   number and statistic must come from an API response or a fetched page in the current run.
   If you cannot retrieve it, the field stays empty and the record is marked `unverified`.

2. **Never fill a gap with a plausible value.** No inferred sample sizes, no "approximately",
   no reconstructing a figure number from context. Empty is correct; invented is a defect.

3. **Verification is a separate step from extraction.** The agent that checks a claim must
   re-read the source without seeing the extraction. Self-checked claims do not count as
   verified.

4. **Failed retrieval stays visible.** A record whose source could not be fetched is kept with
   `verification_status: unverified` and surfaced in the UI as such. Never silently drop it,
   and never backfill it from a citing paper.

5. **Scope is open-access only** for now. If full text is unavailable, record
   `source_access: abstract_only` and limit the claim to what the abstract supports.

6. **Reviews are maps, not evidence.** Use an open-access review to find primary papers; cite
   the primary paper. Record the review in `found_via`, never in `source`.

7. **Never merge species.** Human and mouse evidence are separate records. Never average,
   combine or let a mouse result stand in for a human one.

8. **Provenance is a required field.** Funder and author-affiliation conflicts go on every
   record, because sponsor-run studies are common in this field.

---

## Evidence schema

One row = one claim. This is the spine; every page in the app is a query over this table.

```
claim_id            stable slug
statement           one sentence, plain language, no hedging
entities            [{type: gene|cell_state|pathway|organ|drug|cohort, id, label}]
relation            expresses | activates | inhibits | correlates_with |
                    differentiates_into | predicts | localizes_to | reduces | increases
direction           up | down | unchanged | n/a
evidence_class      rna_expression | protein_in_tissue | spatial | inferred_signalling |
                    perturbation_ex_vivo | perturbation_in_vivo | genetic_association |
                    clinical_outcome
species             human | mouse | rat | in_vitro_human | other
system              e.g. "explanted lung, transplant", "precision-cut lung slice", "bleomycin mouse"
cohort_n            {disease: int, control: int}  — null if not stated
dataset_accession   [GEO/EGA/SRA ids]  — two papers on one dataset = one cohort
assay               scRNA-seq | IHC | Visium | ECL | qPCR | GWAS | RCT | ...
comparator          what it was measured against
result              numbers and p-values exactly as reported
limitation          what this specifically does NOT show
provenance          {funder, author_coi, peer_reviewed: bool}
source              {pmid, doi, journal, year, first_author, figure, url}
source_access       full_text_oa | abstract_only | preprint | press_release
found_via           optional: review or paper that pointed here
supporting_quote    verbatim span from the source, <= 25 words
verification_status verified | unverified | failed | conflicting
verified_on         ISO date
label_mapping       for cell states: each atlas's original label + provisional: bool
contested           optional: what is disputed about this claim and by whom
```

### Cell-state label harmonization

Adams, Habermann, Tsukui and Valenzi use different names for overlapping populations. Always
record each atlas's own label and mark the mapping `provisional: true` unless the papers
explicitly equate them. Do not silently unify names.

---

## Stack

- **Pipeline**: Python 3.11+. Pydantic for the schema. NCBI E-utilities and Europe PMC for
  retrieval. Store as JSONL plus DuckDB for querying.
- **Frontend**: Vite + TypeScript. Three.js for the 3D niche module. No backend — the pipeline
  emits static JSON the site reads.
- **Tests**: pytest. Every schema change needs a migration test.

```
/pipeline      retrieval, extraction, verification agents
/schema        pydantic models + JSON schema
/data          evidence.jsonl, gold/, exports/
/eval          gold standard set + metrics harness
/web           the site
```

---

## Measurement (do not skip)

A hand-curated **gold standard of >= 50 claims** lives in `/eval/gold/`. Every pipeline change
reports precision and recall against it, plus citation error rate before and after
verification. These numbers go in the README. They are the main evidence that this project is
rigorous rather than merely large, and they are what makes it credible to an employer.

Include hard cases in the gold set deliberately: a null result, a mouse-only finding, a
tissue-level effect that could be misattributed to one cell type, and a retracted or
contradicted claim.

---

## Conventions

- Gene symbols in `UPPERCASE` for human, `Title case` for mouse. Render in monospace.
- Every page shows a visible `last updated` date.
- Evidence class is shown in the UI on every claim. Never present an inferred ligand–receptor
  pair and an assayed one with the same styling.
- Prefer stubs over thin content. Three fully verified tabs beat ten half-filled ones.
