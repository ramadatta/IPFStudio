# Design decisions

Decisions that refine or depart from CLAUDE.md. Each one says what changed and why.

## 2026-11-26: Schema v1.0.0

**What "verified" means.** It means FIDELITY: someone re-read the retrieved bytes
and they say what the claim says. It says nothing about source QUALITY, which
`source_access` and `provenance.peer_reviewed` already carry. A verified record
needs `supporting_quote` plus one of: `pmid`, `doi`, or `url` + `content_sha256` +
`raw_cache_path`. Any source without a PMID must carry `content_sha256` so the
verification can be reproduced.

**`cohort_n` is a list of arms.** CLAUDE.md has `{disease, control}`. That shape
can't represent two disease arms (Valenzi: IPF + SSc-ILD) or a disease
comparator (Adams: COPD), and it has no field for cell counts. It is now
`Cohort{arms: [CohortArm{label, role, n_subjects}], n_cells}` with
`role ∈ {disease, comparator_disease, control}`.

**`protein_complex` entity type.** αvβ6 is not a gene. Calling it ITGAV or ITGB6
misattributes the claim. Member genes go on the registry entity.

**Drug development status is not evidence.** A sponsor's decision to discontinue
a programme says nothing about biology. It goes on the drug's
`RegistryEntity.development_status` as a sourced field and appears on the
Therapeutics view, never in the evidence ledger. Trial *numbers* from a press
release are `clinical_outcome` with `source_access=press_release` and
`peer_reviewed=false`. That combination is what marks them provisional; no
separate evidence class is used.

**Entity normalisation.** Claims point at a canonical registry id and keep the
source's own wording in `source_label`. Synonyms (e.g. code name ↔ INN) are
`EntityAlias` rows with `provisional=true` until a fetched page states the
equivalence (`evidence_url` + `evidence_quote`).

**Added fields:** `verification_reason`, `extraction_run_id`,
`verification_run_id`, `schema_version`. A record whose two run ids match is
rejected as self-verified.

**Verifier model differs from extractor model.** When two runs of the same model
agree, part of that agreement is shared style, which inflates precision. The
pipeline refuses to run if both models are configured the same, and it records
the model that actually served each response.

**No precision/recall in the README until the gold set has ≥ 50 claims.** A
number computed over 3 claims is noise.

## CLAUDE.md sync

~~CLAUDE.md is out of date~~. Resolved on 2026-11-27: CLAUDE.md now documents the
current schema, and `tests/test_claude_md.py` fails if a field or the version drifts.
CLAUDE.md states the rules; this file records why each one changed.

## 2026-11-26: Schema v1.1.0, adding `CohortArm.n_samples`

Valenzi 2021 reports "IPF (n=8 samples) and SSc-ILD (n=8) ... (n=5)", taking
separate upper- and lower-lobe samples per patient. The patient count can be
worked out by arithmetic, but the paper never states it, so `n_subjects` stays
null (Rule 2) and the counts go in `n_samples`. Ranges such as Decaris's "4–5
independent IPF tissues" fit neither integer field. They stay verbatim in
`result`, and both counts stay null.

## 2026-11-26: Extraction

- **Source for bexotegrast = PLN-74809.** The registry records NCT04396756 and
  NCT04072315 list the intervention only as "PLN-74809", with no `otherNames`.
  "Bexotegrast" appears there only in auto-linked (`DERIVED`) citations, which
  the registry doesn't itself assert. The alias's evidence is therefore the
  trial's own publication, Lancaster 2024 (PMID 38843105): "Bexotegrast
  (PLN-74809) is an oral, once-daily, investigational drug". Mooney 2025 (PMID
  39499805) independently says the same.
- **Bibliographic fields never come from the model.** pmid, doi, journal, year,
  first author and retraction status are copied from the cached API metadata.
- **Deterministic guards after the model.** Quotes, funding and COI must be
  verbatim. Numbers in `result` and cohort counts must appear in the source.
  Figure labels and accessions must appear in the source. Anything that fails
  is emptied, and a note is written to `*.rejects.jsonl`.
- **Unresolved entities** get an id of the form `unresolved:<type>:<slug>`.
  They stay visible and are never guessed into a registry id.
- **Integrin complex membership** (αvβ6 = ITGAV+ITGB6) is recorded as
  nomenclature on the registry entity, not as a sourced claim.
- **Refusal fallbacks are not enabled.** A server-side fallback silently
  switches the model, which could make the verifier the same model as the
  extractor. A refusal is recorded as a reject (extraction), or as
  `unverified` with a reason (verification).

## 2026-11-26: Gold set and metrics

- **Gold entries are not marked human-reviewed.** Claude built the 11 gold
  records from cached text, and three of them correspond to your assertions.
  All 11 have `human_reviewed=false` and record status `unverified` until you
  sign off on each record as written. Where the source disagrees with an
  assertion, the disagreement is listed in `discrepancies`.
- **Precision is computed only on sources whose gold is exhaustive.** On other
  sources, an unmatched prediction may simply be a claim nobody has curated
  yet. Currently only the BEACON release is exhaustive. When expanding to 50,
  curate some papers exhaustively (every own-data finding in the Results
  section) so precision has a real denominator.
- **Recall scope comes from the extraction run manifest, not from the
  predictions.** Otherwise a source that yielded zero claims would silently
  drop out of the denominator. A test caught exactly that bug.
- **Citation error rate** has four checks: (a) missing or non-verbatim quote,
  (b) identifier disagrees with API metadata, (c) wrong figure label on a
  matched claim, (d) a claim attributed to an exhaustive source that doesn't
  contain it.

## 2026-11-27: Schema v1.2.0, provenance of the bytes themselves

- `Source.capture_method` (`api | http_fetch | manual`) and `captured_on`. Pliant's IR
  page blocks automated clients, and we don't spoof a user agent. The user will
  capture it from a browser instead. A `manual` capture must carry
  `captured_on`, `content_sha256` and `raw_cache_path`.
- `Source.corroborated_by: [SourceCopy]`. Newswire reprints of a release are kept
  as corroboration only. The claim cites the sponsor's own page. Reprints are
  never cited and never stand in for the original.
- The user asked for CLAUDE.md "at 1.1.0". By the time it was updated, the
  manual-capture fields had already moved the schema to 1.2.0, so CLAUDE.md
  documents 1.2.0.
- All JSONL loaders (verify, store, eval) now run `schema.migrations.migrate`, so
  older records upgrade on load instead of failing.
- Scoring uses only `human_reviewed` gold entries (see the CLAUDE.md
  Measurement section). Gold derived by a model from the pipeline's own cached
  text is circular.

## 2026-11-27: Manual capture, alias gold, review freeze

- **BEACON primary source.** Pliant's IR page, once you register it with
  `pipeline.retrieve register-manual ... --label pliant-beacon-ipf-2025-06-27`, becomes
  the source automatically (`pipeline/sources.py`). The newswire reprints then move
  into `corroborated_by`. Each gold quote and the registry status quote must also
  appear in every corroborating copy, or the build aborts. A refresh never overwrites
  a manual capture.
- **What "add Lancaster to gold" meant here.** The alias is an equivalence ("X is
  Y"), which a ClaimRecord can't express. Aliases became their own extracted and
  verified record (`AliasAssertion`), scored against gold *groups*. Lancaster states
  three: the drug, INTEGRIS-IPF and BEACON-IPF (each with protocol code and NCT ID).
  Its alias gold is exhaustive, and it includes a trap: the study code
  "PLN-74809-109" is not a drug alias. No Lancaster *claims* (INTEGRIS-IPF outcomes)
  are in gold yet.
- **Reviewed gold is frozen.** `build_gold` never overwrites an entry with
  `human_reviewed: true`. If it would produce something different, it keeps the
  reviewed entry and writes the new version, with the changed fields, to
  `eval/gold/proposed_changes.jsonl`.
- **Scoring uses reviewed gold only.** With zero reviewed entries, `eval.metrics`
  computes no precision or recall at all, only counts.
- **Registry trial aliases** (PLN-74809-IPF-202/206, both NCT IDs) take Lancaster as
  their evidence. `cohort:integris-ipf` was added.

## 2026-11-27: Verifier audit and run report

- **The audit verifier is a third model.** You asked to re-verify a sample "with
  the stronger model". The stronger pipeline model, `claude-opus-5-5`, is the
  extractor, so using it would break the different-model rule. `eval.verifier_audit`
  defaults to `claude-fable-5-2` and refuses any model that is the extractor or the
  primary verifier. It uses a stratified 20-claim sample, so failures and
  unverifieds are represented, and it never writes to evidence.jsonl.
- **`pipeline.run_report`** gives draft vs verified counts and buckets every
  non-verified outcome and every extraction error by reason. Refusals are broken
  out by `stop_details.category`.
- **Two bugs fixed.** (1) Several functions bound default output paths at
  import time, so a monkeypatched path in tests didn't apply, and an end-to-end
  test wrote two fake claims into the real `data/evidence.jsonl` (deleted; no
  real run had happened). (2) A session-wide guard in `tests/conftest.py` now
  fails the suite if any test modifies `data/`, gold, reports, the README or the
  schema.

## 2026-11-27: Raw cache size policy

- **What changed.** Source bytes in `data/raw/` move to git-lfs from now on. The
  1.1 MB already in git history stays there, since rewriting history for that
  isn't worth it. Sidecars and manifests stay in plain git.
- **Caps** are enforced by a test: 25 MB per file, 1 GB total.
- **Why not just stop committing raw bytes** and re-fetch by sha256? Manual
  captures (the Pliant IR page) can't be re-fetched, and OA pages can change or
  disappear. The cached bytes are the evidence that verification was run against.
- **Caveat.** Any remote you push to must support LFS, and LFS storage on hosted
  remotes is metered. Check the quota before the corpus grows past a few hundred
  papers.

## 2026-11-27: Schema v1.3.0, model provenance per record

- **Backend.** It is now Blablador (OpenAI-compatible). You don't have an
  Anthropic key.
- `extraction_model` and `verification_model` (`ModelRef{provider, id, family}`)
  go on every claim and alias record. A record with both models refs is rejected if
  the ids match or the **families** match. Two sizes of one family aren't
  independent.
- `supporting_quote_chunk` and `verification_chunks` record which section chunk
  the quote came from and which chunks the verifier saw.
- Older records keep the new fields empty. Back-filling the model would be
  inventing provenance.
