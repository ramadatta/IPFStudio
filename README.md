# IPF Studio: evidence pipeline

**Every claim traced to its source.** This repository holds the data layer for IPF
Studio: a table of single-sentence claims about idiopathic pulmonary fibrosis. Each
claim is tied to a retrieved, hashed copy of its source and to a verbatim supporting
quote. Every claim was checked by a verification pass that re-read the source
without seeing how the claim was extracted.

A minimal evidence browser lives in [web/](web/) (see *Site* below). The rules are in [CLAUDE.md](CLAUDE.md), and the places
where practice refined them are in [DECISIONS.md](DECISIONS.md).

## Pipeline

```
retrieve  ──►  data/raw/          cached API responses + sha256 sidecars (write-once)
extract   ──►  data/drafts/       draft claims, all `unverified`, plus a rejects/notes file
verify    ──►  data/evidence.jsonl  each claim: verified | failed | conflicting | unverified + reason
store     ──►  data/evidence.duckdb, data/exports/evidence.json
eval      ──►  eval/reports/      precision, recall, citation error rate vs eval/gold/
```

| Stage | Module | What it guarantees |
|---|---|---|
| Retrieve | [pipeline/retrieve.py](pipeline/retrieve.py) | Uses Europe PMC (OA full text), NCBI esummary cross-check, ClinicalTrials.gov v2 and plain URLs. Every response is cached once with a SHA-256. Later stages never touch the network. |
| Extract | [pipeline/extract.py](pipeline/extract.py) | Runs one call per section chunk ([pipeline/chunk.py](pipeline/chunk.py)). The model proposes claims; code then empties any quote not verbatim in the section it was shown, and any number, figure label, accession, funding or COI text that isn't in the source. Bibliographic fields come from API metadata only. |
| Verify | [pipeline/verify.py](pipeline/verify.py) | A model from a **different family** gets the claim card (statement, entities, relation, direction, species, evidence class) and source sections chosen from that card, nothing from the extraction. It must quote the source verbatim: one contiguous span of at most 25 words. A failing quote is labelled by cause (over length, stitched with "...", not in source), and the verifier gets one correction retry. Matching is never relaxed. Code then decides the status. A third-family model re-verifies a sample every run. |
| Registry | [pipeline/registry.py](pipeline/registry.py), [data/entities.jsonl](data/entities.jsonl) | Normalises entities to canonical ids. Aliases are provisional until a fetched source states the equivalence. |
| Schema | [schema/models.py](schema/models.py) | Pydantic v2 models and JSON Schema export. A verified record must have a quote plus a pmid, a doi, or a url + sha256 + cache path. |

## Running it

```bash
uv sync
git lfs install --local             # raw source bytes are stored with git-lfs
export BLABLADOR_API_KEY=...        # LLM backend (OpenAI-compatible, Helmholtz / FZ Jülich)
export NCBI_API_KEY=...             # optional: raises NCBI limit from 3/s to 10/s
```

**0. Choose models from the live catalog (no ids are hardcoded).**

```bash
uv run python -m pipeline.model_config list    # prints + logs GET /v1/models; writes config/models.json template
# edit config/models.json: an exact id and its family for extract, verify, audit;
# three DIFFERENT families (two sizes of one family are not independent)
uv run python -m pipeline.model_config check   # validates ids against the catalog and the family rules
```

Every stage repeats this check at startup and fails loudly if a configured id has left the
catalog. Optional tuning: `IPF_CHUNK_CHARS` (section chunk budget, default 20000),
`IPF_VERIFY_CONTEXT_CHARS` (default 24000), `IPF_VERIFY_WINDOWS` (default 3), `IPF_AUDIT_N`
(default 20), `IPF_JSON_MODE=1` (also request `response_format=json_object`).

**Smoke run (one paper).**

```bash
uv run python -m pipeline.extract paper 34666752
uv run python -m pipeline.verify data/drafts/<ext-run-id>.jsonl         # includes the routine audit
uv run python -m pipeline.run_report <ext-run-id> --verify-run <ver-run-id>
```

If a run is throttled or killed, re-run the same command with `--run-id <id>`. Finished
calls replay from `data/llm_cache/`.

**1. Primary source for BEACON-IPF (one-time, by hand).** Pliant's IR site blocks automated
clients. Save the 27 June 2025 release from a browser ("Webpage, HTML only"), then:

```bash
uv run python -m pipeline.retrieve register-manual ~/Downloads/release.html \
    --url "<the IR page URL>" --captured-on YYYY-MM-DD --label pliant-beacon-ipf-2025-06-27
uv run python -m pipeline.build_registry && uv run python -m eval.build_gold
```

From then on, the IR capture is the cited source and the newswire reprints are
`corroborated_by` only. Every quote must appear in every copy, or the build aborts.

**2. Extract, verify, report.**

```bash
uv run python -m pipeline.extract paper 33859634 34666752 38843105
uv run python -m pipeline.extract beacon
uv run python -m pipeline.verify data/drafts/<ext-run-id>.jsonl      # claims + aliases + routine audit
uv run python -m pipeline.run_report <ext-run-id> --verify-run <ver-run-id>
uv run python -m pipeline.store --export
```

**3. Score, only once gold is human-reviewed.** In `eval/gold/claims.jsonl` and
`eval/gold/aliases.jsonl`, set `"human_reviewed": true` on each entry you have checked
against the source. `build_gold` never overwrites a reviewed entry: if it would produce
something different, it writes `eval/gold/proposed_changes.jsonl` instead. With no
reviewed gold, `eval.metrics` computes no precision or recall at all.

```bash
uv run python -m eval.metrics --drafts data/drafts/<ext-run-id>.jsonl --write-readme
uv run pytest
```

## What the status means

`verified` is about **fidelity**: the retrieved bytes say what the claim says. It is
not a quality grade. Quality is shown separately by `source_access` (full text,
abstract only, preprint, press release) and `provenance.peer_reviewed`. A verified
press-release claim is a faithful report of what the sponsor said, and nothing more.

## Seed corpus: what the sources say vs. what was asserted

The three seed sources were given as hand-verified assertions. When each was fetched
and checked, the source disagreed with the assertion in five places. They are recorded
on the gold entries (`discrepancies`) and **not reconciled**:

1. **Valenzi 2021, cohort.** The counts 8 / 8 / 5 are *samples* ("IPF (n=8 samples)"),
   with upper and lower lobes taken per patient. The paper does not state patient
   counts, so `n_subjects` is null.
2. **Valenzi 2021, figure.** The Fig 5C legend *shows* ITGAV/ITGB6 expression. The
   sentence stating "elevated integrin αVβ6" cites Supplemental Figure 12.
3. **Decaris 2021.** The 54% COL1A1 reduction is for PLN-74809. The other dual-inhibition
   arm (3G9 + Compound A) gave 39%.
4. **BEACON-IPF.** 72 mL (p<0.05) at Week 12 is the 160 mg arm. The 320 mg arm gave
   46 mL (p>0.05).
5. **BEACON-IPF.** The release says "average time to disease progression ... 33 weeks".
   It does not say mean.

**bexotegrast = PLN-74809.** The trial registry records (NCT04396756, NCT04072315) name
only "PLN-74809". The equivalence is taken from the trial's own publication, Lancaster
2024 ([PMID 38843105](https://doi.org/10.1164/rccm.202403-0636oc)): "Bexotegrast
(PLN-74809) is an oral, once-daily, investigational drug". Decaris names only PLN-74809,
and it resolves to `drug:bexotegrast` at extraction.

**The discontinuation** is stored on the drug's registry entry as `development_status`,
not as an evidence claim. Pliant's own IR page (HTTP 403 to automated clients; no 8-K
that day) becomes the source once it is captured by hand. Until then, a newswire reprint
stands in, and a second reprint with identical text corroborates it.

## Measurement

<!-- metrics:start -->

_Last updated: 2026-11-27_

**Gold set:** 11 claims (0 human-reviewed). Hard cases: assertion_mismatch × 4, mouse_only × 1, null_result × 5, press_release × 5, tissue_level_not_cell_type × 2.

**Precision, recall and citation error rate are withheld** until 50 gold claims are human-reviewed (0/50). Unreviewed gold was derived from the same cached text the pipeline reads, so scoring against it would be circular; and a number over a handful of claims is noise.

<!-- metrics:end -->

## Site

Live at https://ramadatta.github.io/IPFStudio/ (GitHub Pages).

A static website (Vite + TypeScript, no backend) of overview pages: healthy lung cell types,
IPF cell states, pathways, mechanisms, cell–cell communication and drugs, with cross-links,
a gene index and site-wide search. Each page is a summary of the open-access sources listed
at its foot; every item keeps verbatim source snippets checked against the cached text.

Visuals, all traceable to sources:
- **Figures from the source papers** (`pipeline/figures.py`, curation in
  `data/overview/figures.json`): fetched from PMC's open-access dataset with md5 checks,
  Creative Commons only, shown unmodified with the verbatim legend, licence and credit.
- **Lung tissue diagram** (healthy-lung page): every cell type, placed only where its card's
  `location` puts it (`data/overview/tissue-layout.json`); click for details, double-click to
  open the card.
- **Interactive pathway map** (TGF-β; `pipeline/diagrams.py`, specs in
  `data/overview/diagrams/`): every arrow carries a verbatim quote checked against the cached
  text, its species and its evidence basis (experiment, inferred, or review statement).

```
uv run python -m pipeline.figures fetch     # curated figure images (network, cached)
uv run python -m pipeline.overview export   # pages, figures, diagrams -> data/exports/
cd web && npm install && npm run dev        # or: npm run build -> web/dist/
```

`.github/workflows/pages.yml` rebuilds and publishes the site on every push to `main`, from
the committed export, so the live site shows exactly what is in the repository. Re-run the
export and commit it to change the site. `npm run build` fails if the export is missing.
