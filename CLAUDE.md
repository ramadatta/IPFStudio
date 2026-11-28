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

### Overview pages (amendment, 2026-11-27)

The site's main content is **overview pages**: readable topic summaries (lung cell types,
IPF cell states, markers, later mechanisms, pathways, drugs). They follow lighter rules
than evidence records:

- Sources are open-access **primary atlases and reviews**, fetched into `data/raw/` by the
  pipeline. Here a review may be a source, not only a map (an exception to rule 6). Each page
  lists its sources at the bottom; statements are not cited one by one.
- Rules 1, 2 and 7 still apply. Nothing is written from memory: every statement, gene and
  label must be grounded in a fetched text, and the drafting record keeps a verbatim snippet
  for each item, checked in code against the cached text. Citation metadata comes only from
  API responses. Human and mouse stay separate.
- Every overview page is labelled "Overview" with its `last updated` date, and says that it
  is a summary of the listed sources, not evidence-graded.
- Figures from source papers (`pipeline/figures.py`) are shown unmodified (resized only)
  with their verbatim legend, licence and credit. Only Creative Commons figures from a card's
  own evidence sources; an animal-work legend is never labelled human.

---

## Evidence schema (v1.3.0)

One row = one claim. This is the spine; every page in the app is a query over this table.
The authoritative definition is `schema/models.py` (`SCHEMA_VERSION`). This section must
match it; `tests/test_claude_md.py` fails if a field or the version drifts. Why each change
happened is recorded in `DECISIONS.md`.

```
schema_version      "1.3.0"; older records are upgraded by schema/migrations.py
claim_id            stable slug
statement           one sentence, plain language, no hedging
entities            [{type: gene|cell_state|pathway|organ|drug|cohort|protein_complex,
                      id, label, source_label}]
                    id = canonical registry id; source_label = the source's own wording
relation            expresses | activates | inhibits | correlates_with |
                    differentiates_into | predicts | localizes_to | reduces | increases
direction           up | down | unchanged | n/a
evidence_class      rna_expression | protein_in_tissue | spatial | inferred_signalling |
                    perturbation_ex_vivo | perturbation_in_vivo | genetic_association |
                    clinical_outcome
species             human | mouse | rat | in_vitro_human | other
system              e.g. "explanted lung, transplant", "precision-cut lung slice", "bleomycin mouse"
cohort_n            {arms: [CohortArm], n_cells: int|null}  — null if not stated
  CohortArm         {label, role: disease|comparator_disease|control,
                     n_subjects: int|null, n_samples: int|null}
                    n_subjects = people, only if stated; n_samples = specimens.
                    Ranges ("4-5 tissues") stay verbatim in result; both counts null.
dataset_accession   [GEO/EGA/SRA ids]  — two papers on one dataset = one cohort
assay               scRNA-seq | IHC | Visium | ECL | qPCR | GWAS | RCT | ...
comparator          what it was measured against
result              numbers and p-values exactly as reported
limitation          what this specifically does NOT show
provenance          {funding_statement, funders, author_coi, sponsor_affiliated,
                     peer_reviewed: bool}   — null = not retrieved; verbatim when present
source              {pmid, pmcid, doi, url, journal, publisher, year, published_on,
                     first_author, figure, retracted, raw_cache_path, content_sha256,
                     capture_method: api|http_fetch|manual, captured_on,
                     corroborated_by: [SourceCopy]}
  SourceCopy        {url, publisher, raw_cache_path, content_sha256, capture_method,
                     captured_on}  — corroboration only, never cited
source_access       full_text_oa | abstract_only | preprint | press_release
found_via           optional: review or paper that pointed here
supporting_quote    verbatim span from the source, <= 25 words
verification_status verified | unverified | failed | conflicting
verification_reason required for every status except unverified
verified_on         ISO date
extraction_run_id   run that produced the draft
verification_run_id run that checked it; must differ from extraction_run_id
extraction_model    ModelRef {provider, id, family} — exact id from the provider catalog
verification_model  ModelRef; different id AND different family from extraction_model
supporting_quote_chunk  section chunk the quote came from (e.g. "results/3", "figure_legends/1")
verification_chunks chunks the verifier was shown (chosen from the claim card, never from
                    the extraction's chunk)
label_mapping       for cell states: each atlas's original label + provisional: bool
contested           optional: what is disputed about this claim and by whom
```

### What "verified" means

`verified` is about **fidelity**: retrieved bytes were re-read and they say what the claim
says. It is not a quality grade; quality is carried by `source_access` and
`provenance.peer_reviewed`. A verified record requires `supporting_quote` AND one of:
`source.pmid`, `source.doi`, or `source.url` + `content_sha256` + `raw_cache_path`.
Any source without a PMID must carry `content_sha256`. A `manual` capture requires
`captured_on`, `content_sha256` and `raw_cache_path`.

The verifier must be a **different model from a different family** than the extractor. Two
sizes of one family share training data and failure modes, so their agreement is not
independent; same-model agreement is partly style agreement and inflates precision. The
routine audit model must differ in family from both. Model ids are never hardcoded: they are
configured in `config/models.json`, checked against the provider's `GET /v1/models` at the
start of every stage, and the run fails loudly if one is missing.

### Entity registry

`data/entities.jsonl` holds canonical entities. Synonyms (code name ↔ INN) are aliases that
stay `provisional` until a fetched source states the equivalence. A drug's development
status (e.g. "discontinued in IPF") is a sourced field on the registry entity, not an
evidence claim: it is not evidence about biology.

Equivalences a source states ("Bexotegrast (PLN-74809)") are extracted and verified as
**alias assertions**, a separate table from claims (`data/aliases.jsonl`), and scored against
gold alias groups in `eval/gold/aliases.jsonl`:

```
AliasAssertion      {alias_id, entity_type, name, alias, resolved_entity_id, source,
                     source_access, supporting_quote, verification_status,
                     verification_reason, verified_on, extraction_run_id,
                     verification_run_id, extraction_model, verification_model,
                     supporting_quote_chunk}
                    verified => the supporting quote contains both names
```

### Cell-state label harmonization

Adams, Habermann, Tsukui and Valenzi use different names for overlapping populations. Always
record each atlas's own label and mark the mapping `provisional: true` unless the papers
explicitly equate them. Do not silently unify names.

---

## Stack

- **Pipeline**: Python 3.11+. Pydantic for the schema. NCBI E-utilities and Europe PMC for
  retrieval. Store as JSONL plus DuckDB for querying.
- **LLM backend**: behind a provider interface (`pipeline/llm.py`); currently Blablador
  (OpenAI-compatible, `BLABLADOR_API_KEY`). Model ids and families live only in
  `config/models.json` and are checked against `GET /v1/models` at the start of every stage.
  Assume weak structured output: JSON-only contract, tolerant parsing, bounded retries, and
  parse failures counted and reported as a metric in their own right. Sources are processed in
  section chunks (`pipeline/chunk.py`); every quote records its chunk. Every stage is
  resumable through the LLM response cache (`data/llm_cache/`).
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

### Raw cache policy

`data/raw/` holds the exact bytes every claim was verified against, so it is committed.
Source bytes go through **git-lfs** (`.gitattributes`); `*.meta.json` sidecars and
`paper.json` manifests stay in plain git so provenance diffs stay readable.
`tests/test_raw_cache_policy.py` enforces: <= 25 MB per file, <= 1 GB total, a meta sidecar
for every cached file, and the known layout (`papers/ trials/ url/ search/`). Raising a cap is
a decision for `DECISIONS.md`, not a quiet edit. Manual captures can never be re-fetched, so
they must never be dropped from the cache.

`data/llm_cache/` keeps every raw model response, which is the audit trail of what each model
actually said. It is committed in plain git and capped at 200 MB by the same test.

---

## Measurement (do not skip)

A hand-curated **gold standard of >= 50 claims** lives in `/eval/gold/`. Every pipeline change
reports precision and recall against it, plus citation error rate before and after
verification. These numbers go in the README. They are the main evidence that this project is
rigorous rather than merely large, and they are what makes it credible to an employer.

Only gold entries with `human_reviewed: true` are scored. Gold that a model derived from the
same cached text the pipeline reads is circular, so it does not count. No precision or recall
goes in the README until there are >= 50 human-reviewed claims.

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
