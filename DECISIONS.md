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

## 2026-11-27: Blablador backend, weak structured output, chunking

- **Provider interface.** `Provider.chat()` and `Provider.list_models()` sit under
  `JsonLLM.complete_json()`. Extraction and verification see only `complete_json`.
  Switching to another OpenAI-compatible host means a new entry in `PROVIDERS`
  plus `config/models.json`.
- **No model ids in code.** `config/models.json` lists one id and one family per
  role. Each stage starts by calling `GET /v1/models`, logs the catalog to
  `data/runs/catalog-*.json`, and fails if a configured id is missing.
- **Families.** extract, verify and audit must have pairwise-different ids and
  declared families. As a cross-check, family names found in the id strings
  (llama, qwen, mistral and so on) must agree with the declaration, and no two
  roles may share one. Known gap: a fine-tune whose id hides its base model
  (e.g. a Llama derivative with a brand name) can't be caught from the string.
  The declared family is then trusted, and the run logs a warning.
- **Ids that look like aliases** get a warning. The model behind an alias can
  change between runs, which breaks per-record provenance.
- **Structured output is assumed weak.** The JSON-only contract (schema in the
  system prompt) is checked by a tolerant parser that strips `<think>` blocks
  and code fences, takes the first balanced object, and recovers from trailing
  commas. Validation uses jsonschema. Up to 2 correction retries feed the error
  back. Counted per call: `parse_failures` (not JSON), `schema_failures` (wrong
  shape), `refusal_texts`, retries, and calls that still failed. They're
  reported in the manifests, the run report, the eval report and the README.
  `IPF_JSON_MODE=1` also sends `response_format=json_object` for servers that
  support it.
- **Refusals with open models.** `finish_reason=content_filter` counts as a
  refusal. So does a reply where every attempt is refusal-like prose. There is
  no categorised `stop_details` here.
- **Chunking.** Calls go by section, not by character count. Claims come from
  abstract, results, figure legends, tables and press-release sections.
  Aliases are also taken from methods, introduction and discussion. Funding
  and COI come from one dedicated provenance call. A quote must be verbatim in
  the *section the model was shown*, which is stricter than "anywhere in the
  paper". The location is recorded as `chunk#part`.
- **Verifier excerpts.** Chunks are ranked by overlap with the claim card,
  never by the extraction's chunk, up to 24k characters per window. A
  `not_found` verdict tries the next window, up to 3 windows, so a claim isn't
  failed just because the ranking missed its section.
- **Duplicates.** The same statement from two sections is kept once (first
  seen). Paraphrased duplicates across sections are *not* merged automatically.
  They will appear as precision misses, which is the honest default.
- **Rate limits and resuming.** On a 429, wait max(Retry-After, 60 s × 2^k),
  capped at 15 min, for up to 8 attempts. Transient 5xx and timeouts back off
  from 5 s. Every response is cached atomically in `data/llm_cache/`. Re-running
  with `--run-id` replays finished calls for free. Extraction flushes outputs
  after each source, and verification merges evidence after each claim.
- **Routine audit.** It now runs at the end of every `pipeline.verify`, on a
  stratified 20-claim sample (`--no-audit` to skip).

## 2026-11-27: First real calls; DeepSeek thinking switched off for extraction

- **What happened.** The first smoke run hung. All three models answered a
  one-word prompt in 0.3–1.5 s. On the Decaris abstract, though,
  DeepSeek-V4.1-Flash produced 13,318 characters of hidden reasoning in 240 s
  without starting its answer. The client's 300 s total timeout then fired, and
  the backoff loop retried the *identical* request. That can never succeed, so
  the run stalled.
- **Fix 1: per-model options in config.** `config/models.json` takes an
  optional `extra_body` per role. The extractor uses
  `chat_template_kwargs: {thinking: false}`. A probe showed the first output
  token at 0.7 s and the abstract done in ~90 s. The options are recorded in
  each run manifest and are part of the LLM cache key.
- **Fix 2: streaming with a total budget.** Responses stream, and the read
  timeout (120 s) applies to gaps between chunks, not the whole generation.
  `IPF_CALL_BUDGET_S` (default 600) ends runaway generations with a hard error
  that is never retried identically. Hidden reasoning volume is counted per
  call (`reasoning_chars`).
- **Trade-off.** Extraction without thinking may be less careful. The
  deterministic guards (verbatim quotes, numbers in source) and the blind
  verifier exist to catch exactly that. The verifier and auditor keep their
  defaults until a run shows they need changing.

## 2026-11-27: Verifier quote check reports its cause; one correction retry

- **What happened.** In the first verify run (`ver-20261127T004041-c0b00e`),
  47 of 99 claims ended `unverified` because no verifier quote passed the check.
  Every record carried the same reason, "not found verbatim in cached source",
  but there were three different causes. In 27 claims the quote *was* verbatim
  but over the 25-word cap. In 12 it stitched verbatim fragments together with
  "...". In 8 the text was changed, for example a statistic altered from
  P < 0.0001 to P < 0.001, or a Table 1 row rebuilt. The text normalisation
  was not at fault.
- **Decision: matching is not relaxed.** Accepting stitched fragments, fuzzy
  matches or trimmed long quotes would let a quote join or edit source text in
  ways that change its meaning. The P-value case shows such edits do happen.
- **Fix 1: one honest cause per failing quote.** The causes are `over_length`,
  `ellipsis_stitched`, `not_in_source` and `no_quotes`. The reason names the
  worst cause first, and the run report buckets each separately. Old reasons
  are bucketed as "legacy, cause not recorded".
- **Fix 2: one correction retry.** It runs only when no quote passes. It uses
  the same excerpts, and the prompt adds only the verifier's own previous
  answer plus what was wrong with its quotes, nothing from the extraction. The
  verdict comes from the retry's answer, which may differ from the first
  verdict; both verdicts are recorded in the call log. A retry served by the
  extraction model is discarded.
- **Fix 3: prompt.** It asks for one contiguous span of at most 25 words, with
  no "...", and a clause rather than the whole sentence. It also forbids
  rebuilding table rows. This changes `prompt_sha256`, so earlier cached
  verifier responses do not replay under the new prompt.
- **Fix 4: metric.** `quote_metrics` (and `alias_quote_metrics`) in the verify
  manifest: first-pass failures by cause, retries, retries that resolved the
  quote, retry errors, and claims still without a usable quote, by cause.

## 2026-11-27: Overview pages become the main site; reviews allowed as their sources

- **What the user asked for.** A readable website that summarises the literature
  by topic: lung cell types, IPF disease cell states, markers, then mechanisms,
  pathways, cell–cell communication, and drugs. Per-statement citations are not
  wanted.
- **Conflict.** CLAUDE.md required every claim to trace to a primary source,
  and rule 6 allowed reviews only as maps to primary papers. The user chose
  review-grounded overview pages, with sources listed at the bottom of each
  page.
- **Decision.** Overview pages are a separate, lighter tier. Open-access primary
  atlases and reviews are fetched by the pipeline and are the only allowed
  inputs. Nothing is written from memory. Each drafted item keeps a verbatim
  snippet from a fetched text, checked in code. Human and mouse stay separate.
  Each page is labelled "Overview" and lists its sources.
- **Evidence browser.** Set aside: removed from the site, code kept. The
  claim-level pipeline stays in the repository.
- **First pages.** Healthy lung cell types, IPF disease cell states, and a
  markers table.

## 2026-11-27: Bexotegrast moved to "Tried and failed" on the registry record

- **What the sources say.** The cached open-access sources (the 2024 INTEGRIS-IPF
  paper, the 2025 PET paper, and 2025 and 2026 reviews) describe BEACON-IPF as
  planned or ongoing.
- **What the registry says.** ClinicalTrials.gov, fetched 2026-11-27, lists
  NCT06097260 as terminated with the reason "DSMB recommendation". It lists no
  active IPF trial of the drug.
- **Decision (the user's).** The card moves to "Tried and failed" and shows a
  placement note saying why. The card's own text, which is grounded in the
  reviews, is unchanged, so the disagreement stays visible. Registry checks
  still never move cards automatically.

## 2026-11-28: Figures from source papers on overview pages

- **What the user asked for.** Images, so the site is not text only: real figures
  from the source papers where the concept and the figure are clear.
- **Source of images.** PMC's open-access dataset (AWS Open Data bucket
  `pmc-oa-opendata`). The old NCBI OA package service (`oa.fcgi`) no longer
  responds, and Europe PMC's per-figure URLs refuse automated requests. Each
  image goes through the write-once cache with a sidecar, and its md5 must match
  the one PMC publishes in the article's metadata JSON.
- **Licence.** Only Creative Commons licences, taken from PMC's metadata and
  cross-checked against Europe PMC's `paper.json`; if the two disagree the figure
  is not used. Travaglini 2020 has no licence in either source, so none of its
  figures are shown. CC BY-NC is acceptable because the site is non-commercial;
  CC BY-NC-ND figures are shown unmodified. Images are resized only, never cropped
  or edited, and every figure carries a credit line built from API metadata, its
  licence, and a link to the paper.
- **Legend.** The figure label and legend are copied verbatim from the cached
  full-text XML.
- **Curation.** `data/overview/figures.json` lists which figure illustrates which
  card. A code check fails a figure that is not from one of the card's own
  evidence sources, whose legend names nothing the card names, or whose legend
  describes animal work while the entry says `human`. Dense multi-panel atlas
  figures that are unreadable at card size were left out.

## 2026-11-28: One interactive map per pathway and mechanism

- **What the user asked for.** An interactive map for each pathway and each
  mechanism, in addition to the source figures.
- **Maps.** TGF-β, WNT and Notch on the Pathways page; epithelial injury and
  repair, ageing, genetic risk, inflammation, and matrix stiffness on the
  Mechanisms page. "What mouse models can and cannot tell us" has no map: it is
  about the limits of models, not a causal chain, and a map would imply one.
- **Grounding.** Every arrow carries a verbatim quote from a cached source that
  names both ends (checked in code by `pipeline/diagrams.py`). Each arrow records
  its species and its basis separately. A review that describes a specific
  experiment counts as "shown by experiment"; a review that states something
  without saying how counts as "stated by a review".
- **Independent review.** After drafting, a separate agent that had not seen the
  drafting checked each of the 147 arrows against its quote for direction,
  certainty, basis and species. It flagged 16. All were fixed: 5 overstated arrows
  were removed (including a drug's stated aim drawn as a result, and hedged
  statements drawn as firm arrows), species were corrected (e.g. a mouse result
  that was marked "not stated"), and bases were made consistent. The species list
  gained "rat" and "mouse cells in vitro", and the relations gained "recruits",
  so results are no longer forced into a nearby category.
- **Funding.** The evidence panel for each arrow shows the source paper's own
  funding and competing-interest statements, copied verbatim from the cached text.
