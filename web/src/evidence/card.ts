import { h, withCode } from "../dom";
import { ACCESS, EVIDENCE, SPECIES, STATUS } from "./labels";
import type { Claim, ModelRef } from "./types";

const geneTerms = (c: Claim) =>
  c.entities.filter((e) => e.type === "gene").flatMap((e) => [e.label, e.source_label ?? ""]);

function link(href: string, text: string) {
  return h("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);
}

function row(label: string, value: Node | string | null | undefined) {
  if (value === null || value === undefined || value === "") return null;
  return [h("dt", {}, label), h("dd", {}, value)];
}

const model = (m: ModelRef | null) => (m ? `${m.id} (family: ${m.family})` : null);

function citation(c: Claim) {
  const s = c.source;
  const parts = [s.first_author, s.year?.toString(), s.journal].filter(Boolean).join(" · ");
  const links: Node[] = [];
  if (s.pmid) links.push(link(`https://pubmed.ncbi.nlm.nih.gov/${encodeURIComponent(s.pmid)}/`, `PMID ${s.pmid}`));
  if (s.pmcid) links.push(link(`https://pmc.ncbi.nlm.nih.gov/articles/${encodeURIComponent(s.pmcid)}/`, s.pmcid));
  if (s.doi) links.push(link(`https://doi.org/${s.doi}`, `doi:${s.doi}`));
  if (!s.pmid && !s.doi && s.url) links.push(link(s.url, new URL(s.url).hostname));
  const sep = links.flatMap((l, i) => (i ? [" · ", l] : [l]));
  return h("p", { class: "cite" },
    parts || "Source", s.figure ? `, ${s.figure}` : "", " — ", ...sep);
}

function quote(c: Claim) {
  if (!c.supporting_quote) {
    return h("p", { class: "quote-missing" }, "No supporting quote recorded.");
  }
  const confirmed = c.verification_status === "verified";
  return h("figure", { class: `quote ${confirmed ? "" : "quote-unconfirmed"}` },
    h("blockquote", {}, ...withCode(c.supporting_quote, geneTerms(c))),
    h("figcaption", {},
      confirmed ? "Verbatim in the cached source" : "Quote proposed at extraction; the verifier did not confirm this claim",
      c.supporting_quote_chunk ? ` · section ${c.supporting_quote_chunk.split("#")[0]}` : ""));
}

function badges(c: Claim) {
  const st = STATUS[c.verification_status];
  const ev = EVIDENCE[c.evidence_class] ?? { label: c.evidence_class, inferred: false };
  const out: Node[] = [
    h("span", { class: `badge status status-${c.verification_status}`, title: st.help },
      h("span", { class: "icon", "aria-hidden": "true" }, st.icon), st.label),
    h("span", { class: `badge evidence ${ev.inferred ? "inferred" : "assayed"}`,
      title: ev.inferred ? "Inferred from expression, not measured directly" : "Evidence class" }, ev.label),
    h("span", { class: `badge species species-${c.species}` }, SPECIES[c.species] ?? c.species),
  ];
  if (c.provenance?.sponsor_affiliated) {
    out.push(h("span", { class: "badge sponsor", title: "Funded or run by the drug's sponsor; see provenance" },
      "Sponsor-affiliated"));
  }
  if (c.source.retracted) out.push(h("span", { class: "badge retracted" }, "Retracted source"));
  if (c.contested) out.push(h("span", { class: "badge contested" }, "Contested"));
  return h("div", { class: "badges" }, ...out);
}

function details(c: Claim) {
  const s = c.source;
  const p = c.provenance;
  const arms = c.cohort_n?.arms.map((a) => {
    const n = [a.n_subjects != null ? `${a.n_subjects} subjects` : "", a.n_samples != null ? `${a.n_samples} samples` : ""]
      .filter(Boolean).join(", ");
    return `${a.label} (${a.role}${n ? `; ${n}` : "; n not stated"})`;
  }).join("; ");

  return h("details", { class: "more" },
    h("summary", {}, "Study, verification and provenance"),
    h("div", { class: "grid" },
      h("section", {},
        h("h4", {}, "Study"),
        h("dl", {},
          row("System", c.system), row("Assay", c.assay), row("Comparator", c.comparator),
          row("Cohort", arms || null),
          row("Cells", c.cohort_n?.n_cells != null ? String(c.cohort_n.n_cells) : null),
          row("Datasets", c.dataset_accession.join(", ") || null),
          row("Result as reported", c.result),
          row("Does not show", c.limitation),
          row("Relation", `${c.relation} · direction: ${c.direction}`),
          row("Contested", c.contested ? `${c.contested.summary} (${c.contested.disputing_sources.join(", ")})` : null),
        )),
      h("section", {},
        h("h4", {}, "Verification"),
        h("dl", {},
          row("Status", STATUS[c.verification_status].label),
          row("Reason", c.verification_reason),
          row("Verified on", c.verified_on),
          row("Verifier model", model(c.verification_model)),
          row("Extraction model", model(c.extraction_model)),
          row("Runs", [c.extraction_run_id, c.verification_run_id].filter(Boolean).join(" → ") || null),
          row("Sections shown to verifier", c.verification_chunks.join(", ") || null),
        )),
      h("section", {},
        h("h4", {}, "Source and provenance"),
        h("dl", {},
          row("Access", ACCESS[c.source_access] ?? c.source_access),
          row("Peer reviewed", p?.peer_reviewed == null ? "not retrieved" : p.peer_reviewed ? "yes" : "no"),
          row("Sponsor-affiliated", p?.sponsor_affiliated == null ? "not retrieved" : p.sponsor_affiliated ? "yes" : "no"),
          row("Funding", p?.funding_statement ?? "not retrieved"),
          row("Author conflicts", p?.author_coi ?? "not retrieved"),
          row("Found via", c.found_via),
          row("Capture", [s.capture_method, s.captured_on].filter(Boolean).join(", ") || null),
          row("Cached copy", s.raw_cache_path),
          row("SHA-256", s.content_sha256 ? h("code", { class: "hash" }, s.content_sha256) : null),
        )),
    ),
    h("p", { class: "claim-id" }, "claim_id: ", h("code", {}, c.claim_id)),
  );
}

export function card(c: Claim): HTMLElement {
  const entities = c.entities.map((e) =>
    h("span", { class: `entity entity-${e.type}`, title: `${e.type} · ${e.id}${e.source_label && e.source_label !== e.label ? ` · source wording: ${e.source_label}` : ""}` },
      e.type === "gene" ? h("code", { class: "gene" }, e.label) : e.label));
  return h("article", { class: `claim claim-${c.verification_status}`, id: c.claim_id },
    badges(c),
    h("h3", { class: "statement" }, ...withCode(c.statement, geneTerms(c))),
    entities.length ? h("div", { class: "entities" }, ...entities) : null,
    quote(c),
    citation(c),
    details(c),
  );
}
