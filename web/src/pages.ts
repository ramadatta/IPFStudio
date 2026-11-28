import { h, withCode } from "./dom";
import type { DiagramIndexEntry } from "./diagrams/pathway/types";
import { figureStrip, figureThumbs } from "./figures";
import { TOPICS } from "./topics";
import type { GeneIndex, Index, Item, Page, Para, Registry, Section, SourceMeta, Trial } from "./types";

export const PAGE_TITLES: Record<string, string> = {
  "healthy-lung": "Healthy lung", "ipf-cell-states": "IPF cell states", pathways: "Pathways",
  drugs: "Drugs", mechanisms: "Mechanisms", communication: "Communication",
};
const geneChip = (g: string) => h("a", { class: "gene-chip", href: `#/markers?gene=${encodeURIComponent(g)}`, title: `Everything on this site about ${g}` }, g);

// Interactive maps per (page, section), from index.json; set once by main.ts.
let DIAGRAMS: DiagramIndexEntry[] = [];
export function setDiagrams(d: DiagramIndexEntry[]) { DIAGRAMS = d; }
const diagramFor = (page: string, section: string) => DIAGRAMS.find((d) => d.page === page && d.section === section);

// ---------------------------------------------------------------------------
// helpers
// ---------------------------------------------------------------------------
const surname = (s: SourceMeta) => (s.first_author ?? "").split(" ")[0] || `PMID ${s.pmid}`;
export const short = (s: SourceMeta) => `${surname(s)} ${s.year ?? ""}`.trim();
const isReview = (s: SourceMeta) => s.pub_types.some((t) => /review/i.test(t));

function srcMap(page: Page) {
  return new Map(page.sources.map((s) => [s.pmid, s]));
}

function link(href: string, text: string) {
  return h("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);
}

function genesOf(page: Page) {
  return [...new Set(page.sections.flatMap((s) => s.items.flatMap((i) => [...i.markers, ...(i.key_genes ?? [])])))];
}

const BASIS: Record<string, { label: string; help: string }> = {
  human: { label: "Human tissue", help: "Based on lung tissue or samples from people" },
  human_cells_in_vitro: { label: "Human cells in culture", help: "Based on human cells grown in the lab" },
  mouse: { label: "Mouse models", help: "Based on mouse experiments; may not hold in patients" },
  human_and_mouse: { label: "Human and mouse", help: "Combines human and mouse findings; the text says which is which" },
  mixed_species: { label: "Mixed species", help: "Combines findings from several species (e.g. rat, mouse, human cells), some possibly unstated; the text says which is which" },
  not_stated: { label: "Species not stated", help: "The source does not say which species this comes from" },
};

function para(p: Para, genes: string[]) {
  return h("p", {}, ...withCode(p.text, genes));
}

function overviewLabel(page: Page) {
  return h("p", { class: "overview-label" },
    h("span", { class: "pill" }, "Overview"),
    ` A summary of ${page.sources.length} open-access sources, listed at the bottom of the page. `,
    "Not evidence-graded. Last updated ",
    h("time", { datetime: page.generated_on }, page.generated_on), ".");
}

// ---------------------------------------------------------------------------
// communication
// ---------------------------------------------------------------------------
const LR: Record<string, { label: string; help: string }> = {
  inferred: { label: "Predicted from expression data", help: "Found by computational analysis of RNA expression or spatial co-location; not tested by experiment in these sources" },
  assayed: { label: "Shown by experiment", help: "Tested experimentally, e.g. by blocking, knock-down, co-culture, adding the ligand, or protein localisation" },
  inferred_and_assayed: { label: "Predicted and shown by experiment", help: "Predicted from expression data and also tested experimentally" },
  review_statement: { label: "Stated in a review; method not described", help: "A review says this happens but does not describe how it was shown" },
};

function lrTag(basis: string) {
  const b = LR[basis];
  return b ? h("span", { class: `lr lr-${basis}`, title: b.help }, b.label) : null;
}

function pairsTable(page: Page) {
  const rows = page.sections.flatMap((s) => s.items.filter((i) => i.ligand || i.receptor));
  if (!rows.length) return null;
  return h("section", { class: "names-table", id: `${page.id}--pairs` },
    h("h2", {}, "Ligand–receptor pairs at a glance"),
    h("p", {}, "Dashed tags are pairs predicted from expression data only; solid tags were tested by experiment; ",
      "dotted tags are statements in a review that do not say how the interaction was shown. A prediction is a lead, not a demonstration."),
    h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, ...["Ligand", "Receptor", "From", "To", "Evidence"].map((x) => h("th", {}, x)))),
      h("tbody", {}, ...rows.map((i) => h("tr", { class: i.lr_basis === "inferred" ? "row-inferred" : undefined },
        h("td", {}, i.ligand ? h("code", { class: "gene" }, i.ligand) : "—"),
        h("td", {}, i.receptor ? h("code", { class: "gene" }, i.receptor) : "—"),
        h("td", {}, i.sender ?? "—"),
        h("td", {}, i.receiver ?? "—"),
        h("td", {}, h("a", { href: `#/${page.id}/${i.id}` }, i.lr_basis ? lrTag(i.lr_basis) : "—"))))))));
}

// ---------------------------------------------------------------------------
// drugs
// ---------------------------------------------------------------------------
const PATHWAY_ANCHOR: Record<string, string> = { "TGF-β": "tgfb", WNT: "wnt", Notch: "notch" };
const pretty = (s: string | null) => (s ?? "unknown").toLowerCase().replace(/_/g, " ");
const phaseLabel = (p: string[]) => p.map((x) => x.replace("EARLY_PHASE1", "Early phase 1").replace("PHASE", "Phase ")).join("/") || "Phase n/a";
const year = (d: string | null) => (d ? d.slice(0, 4) : "?");

function pathwayLinks(ps: string[]) {
  return ps.flatMap((p, i) => [i ? ", " : "", PATHWAY_ANCHOR[p] ? h("a", { href: `#/pathways/${PATHWAY_ANCHOR[p]}` }, p) : p]);
}

function trialRow(t: Trial) {
  return h("tr", {},
    h("td", {}, h("a", { href: `https://clinicaltrials.gov/study/${t.nct}`, target: "_blank", rel: "noopener noreferrer" }, t.nct)),
    h("td", {}, phaseLabel(t.phases)),
    h("td", {}, h("span", { class: `st st-${(t.status ?? "").toLowerCase()}` }, pretty(t.status)),
      t.why_stopped ? h("div", { class: "why" }, `Why stopped: “${t.why_stopped}”`) : null),
    h("td", {}, `${year(t.start)}–${t.primary_completion ? year(t.primary_completion) : ""}`),
    h("td", {}, t.enrollment != null ? String(t.enrollment) : "—"),
    h("td", { class: "muted" }, t.sponsor ?? "—"));
}

function registryBox(r: Registry) {
  if (r.not_fetched.length && !r.n_trials) {
    return h("div", { class: "registry missing" }, `Registry not checked yet for: ${r.not_fetched.join(", ")}.`);
  }
  const head = h("tr", {}, ...["Trial", "Phase", "Status", "Years", "n", "Sponsor"].map((x) => h("th", {}, x)));
  const top = r.trials.slice(0, 4);
  const rest = r.trials.slice(4);
  return h("div", { class: "registry" },
    h("p", { class: "reg-head" }, h("span", { class: "k" }, "ClinicalTrials.gov: "),
      r.n_trials ? `${r.n_trials} interventional IPF trial${r.n_trials === 1 ? "" : "s"} list this drug` : "no interventional IPF trials found for this name",
      h("span", { class: "muted" }, ` (searched “${r.terms.join("”, “")}”, retrieved ${r.retrieved_on ?? "?"})`)),
    r.n_trials ? h("div", { class: "scroll" }, h("table", { class: "trials" }, h("thead", {}, head), h("tbody", {}, ...top.map(trialRow)))) : null,
    rest.length ? h("details", {}, h("summary", {}, `Show ${rest.length} more`),
      h("div", { class: "scroll" }, h("table", { class: "trials" }, h("tbody", {}, ...rest.map(trialRow))))) : null);
}

function drugsTable(page: Page) {
  const rows = page.sections.flatMap((s) => s.items.filter((i) => i.target).map((i) => ({ s, i })));
  if (!rows.length) return null;
  return h("section", { class: "names-table", id: `${page.id}--map` },
    h("h2", {}, "Where drugs act"),
    h("p", {}, "Each drug's target and the pathways it is linked to, as the sources describe them. Click a pathway to read about it."),
    h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, ...["Drug", "Class", "Target", "Pathways", "Group"].map((x) => h("th", {}, x)))),
      h("tbody", {}, ...rows.map(({ s, i }) => h("tr", {},
        h("td", {}, h("a", { href: `#/${page.id}/${i.id}` }, i.name)),
        h("td", {}, i.drug_class ?? "—"),
        h("td", {}, i.target ?? "—"),
        h("td", {}, ...(i.pathways?.length ? pathwayLinks(i.pathways) : ["—"])),
        h("td", { class: "muted" }, s.title)))))));
}

function mentionedOn(m: NonNullable<Item["mentioned_on"]>) {
  const row = (x: (typeof m)[number]) => h("li", {}, h("a", { href: `#/${x.page}/${x.id}` }, x.label), " ",
    h("span", { class: `tag tag-${x.page}` }, PAGE_TITLES[x.page] ?? x.page));
  const first = m.slice(0, 3), rest = m.slice(3);
  return h("div", { class: "mentioned" }, h("span", { class: "k" }, `Mentioned on ${m.length} other card${m.length === 1 ? "" : "s"}:`),
    h("ul", {}, ...first.map(row)),
    rest.length ? h("details", {}, h("summary", {}, `${rest.length} more`), h("ul", {}, ...rest.map(row))) : null);
}

// ---------------------------------------------------------------------------
// item card
// ---------------------------------------------------------------------------
function itemCard(page: Page, it: Item, genes: string[]) {
  const sm = srcMap(page);
  const label = (pmid: string) => (sm.get(pmid) ? short(sm.get(pmid)!) : `PMID ${pmid}`);
  const labels = it.atlas_labels.length
    ? h("div", { class: "names" }, h("span", { class: "k" }, "Called in the atlases: "),
        ...it.atlas_labels.flatMap((l, i) => [i ? "; " : "", h("span", { class: "lab" }, `“${l.label}”`), ` (${label(l.pmid)})`]))
    : null;
  const basis = it.species_basis ? BASIS[it.species_basis] : null;
  const lrClass = it.lr_basis ? ` item-lr-${it.lr_basis}` : "";
  return h("article", { class: `item${lrClass}`, id: `${page.id}--${it.id}` },
    h("header", {},
      it.group ? h("p", { class: "group" }, it.group) : null,
      h("div", { class: "tags" },
        basis ? h("span", { class: `basis basis-${it.species_basis}`, title: basis.help }, basis.label) : null,
        it.lr_basis ? lrTag(it.lr_basis) : null),
      h("h3", {}, it.name)),
    it.sender || it.receiver ? h("p", { class: "flow" }, it.sender ?? "?", h("span", { class: "arrow" }, " → "), it.receiver ?? "?") : null,
    it.ligand || it.receptor ? h("p", { class: "flow pair" },
      it.ligand ? geneChip(it.ligand) : h("span", { class: "muted" }, "ligand not named"),
      h("span", { class: "arrow" }, " binds "),
      it.receptor ? geneChip(it.receptor) : h("span", { class: "muted" }, "receptor not named in the sources")) : null,
    h("p", { class: "summary" }, ...withCode(it.summary, genes)),
    figureThumbs(it.figures, it.name),
    it.location ? h("p", { class: "field" }, h("span", { class: "k" }, "Where: "), it.location) : null,
    it.aliases?.length ? h("p", { class: "field" }, h("span", { class: "k" }, "Also called: "), it.aliases.join(", ")) : null,
    it.drug_class ? h("p", { class: "field" }, h("span", { class: "k" }, "Class: "), it.drug_class) : null,
    it.target ? h("p", { class: "field" }, h("span", { class: "k" }, "Target: "), ...withCode(it.target, genes)) : null,
    it.pathways?.length ? h("p", { class: "field" }, h("span", { class: "k" }, "Pathways: "), ...pathwayLinks(it.pathways)) : null,
    it.outcome ? h("div", { class: "ipf" }, h("span", { class: "k" }, "Trial results: "), ...withCode(it.outcome, genes)) : null,
    it.status_in_sources ? h("p", { class: "field" }, h("span", { class: "k" }, "Status according to the reviews: "), it.status_in_sources) : null,
    it.placement_note ? h("p", { class: "reg-flag" }, h("span", { class: "k" }, "Why it is listed here: "), it.placement_note) : null,
    ...(it.registry_flags ?? []).map((f) => h("p", { class: "reg-flag" }, h("span", { class: "k" }, "Registry check: "), f)),
    it.registry ? registryBox(it.registry) : null,
    it.changes_in_ipf ? h("div", { class: "ipf" }, h("span", { class: "k" }, "In IPF: "), ...withCode(it.changes_in_ipf, genes)) : null,
    it.related_healthy?.length ? h("p", { class: "field" }, h("span", { class: "k" }, "Related healthy cells: "), it.related_healthy.join(", ")) : null,
    it.markers.length ? h("div", { class: "markers" }, h("span", { class: "k" }, "Markers"),
      ...it.markers.map((m) => h("a", { class: "gene-chip", href: `#/markers?gene=${encodeURIComponent(m)}`, title: `All cells marked by ${m}` }, m))) : null,
    it.key_genes?.length ? h("div", { class: "markers" }, h("span", { class: "k" }, "Key genes"),
      ...it.key_genes.map(geneChip)) : null,
    it.drugs?.length && !it.registry ? h("p", { class: "field" }, h("span", { class: "k" }, "Drugs mentioned: "), it.drugs.join(", ")) : null,
    labels,
    it.naming_note ? h("p", { class: "note" }, ...withCode(it.naming_note, genes)) : null,
    it.uncertainty ? h("p", { class: "uncertain" }, h("span", { class: "k" }, "Open question: "), ...withCode(it.uncertainty, genes)) : null,
    it.links?.length ? h("div", { class: "see-also" }, h("span", { class: "k" }, "See also: "),
      ...it.links.map((l) => h("a", { class: `xl xl-${l.kind}`, href: `#/${l.page}/${l.id}`,
        title: `${l.kind} · ${PAGE_TITLES[l.page] ?? l.page}` }, l.label.replace(/\s*\(.*\)$/, "")))) : null,
    it.mentioned_on?.length ? mentionedOn(it.mentioned_on) : null,
    h("details", { class: "snippets" },
      h("summary", {}, `Source text (${it.evidence.length})`),
      h("ul", {}, ...it.evidence.map((e) => h("li", {}, h("q", {}, e.quote), " — ", label(e.pmid))))),
  );
}

// ---------------------------------------------------------------------------
// pages
// ---------------------------------------------------------------------------
function namesTable(page: Page) {
  const rows = page.sections.flatMap((s) => s.items).filter((i) => new Set(i.atlas_labels.map((l) => l.pmid)).size >= 2);
  if (!rows.length) return null;
  const pmids = [...new Set(rows.flatMap((r) => r.atlas_labels.map((l) => l.pmid)))];
  const sm = srcMap(page);
  return h("section", { class: "names-table", id: `${page.id}--names` },
    h("h2", {}, "Same cells, different names"),
    h("p", {}, "Each atlas names its populations in its own way. The table lists each paper's own label. ",
      "Labels in one row are grouped here because they describe overlapping populations on this page; ",
      "they are not declared identical unless a note on the card says a source equates them."),
    h("div", { class: "scroll" },
      h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, "Population"), ...pmids.map((p) => h("th", {}, sm.get(p) ? short(sm.get(p)!) : p)))),
        h("tbody", {}, ...rows.map((r) => h("tr", {},
          h("td", {}, h("a", { href: `#/${page.id}/${r.id}` }, r.name)),
          ...pmids.map((p) => h("td", {}, r.atlas_labels.filter((l) => l.pmid === p).map((l) => l.label).join("; ") || "—"))))))));
}

function sourcesList(page: Page) {
  return h("section", { class: "sources", id: `${page.id}--sources` },
    h("h2", {}, "Sources"),
    h("p", { class: "muted" }, "Everything on this page is summarised from these open-access papers. ",
      "Open “Source text” on any card to see the passages it is based on."),
    h("ol", {}, ...page.sources.map((s) => h("li", {},
      h("span", { class: "src-title" }, s.title ?? `PMID ${s.pmid}`), " ",
      h("span", { class: "muted" }, [s.first_author, s.journal, s.year].filter(Boolean).join(" · ")),
      isReview(s) ? h("span", { class: "pill small" }, "Review") : h("span", { class: "pill small primary" }, "Primary study"),
      h("span", { class: "links" },
        link(`https://pubmed.ncbi.nlm.nih.gov/${s.pmid}/`, `PMID ${s.pmid}`),
        s.doi ? [" · ", link(`https://doi.org/${s.doi}`, "DOI")] : null,
        s.pmcid ? [" · ", link(`https://pmc.ncbi.nlm.nih.gov/articles/${s.pmcid}/`, "Full text")] : null)))));
}

function section(page: Page, s: Section, genes: string[]) {
  return h("section", { class: "sec", id: `${page.id}--${s.id}` },
    h("h2", {}, s.title, h("span", { class: "count" }, ` ${s.items.length}`)),
    ...(s.intro ?? []).map((p) => para(p, genes)),
    diagramFor(page.id, s.id) ? h("div", { class: "diagram", id: `${page.id}--${s.id}-diagram` },
      h("h3", {}, "Interactive map"),
      h("div", { "data-island": "pathway", "data-spec": diagramFor(page.id, s.id)!.id }, h("p", { class: "loading" }, "Loading the diagram…"))) : null,
    h("div", { class: "items" }, ...s.items.map((i) => itemCard(page, i, genes))));
}

export function topicPage(page: Page) {
  const genes = genesOf(page);
  const toc = h("nav", { class: "toc", "aria-label": "On this page" },
    ...page.sections.map((s) => h("a", { href: `#/${page.id}/${s.id}` }, s.title)),
    namesTable(page) ? h("a", { href: `#/${page.id}/names` }, "Names across atlases") : null,
    drugsTable(page) ? h("a", { href: `#/${page.id}/map` }, "Where drugs act") : null,
    pairsTable(page) ? h("a", { href: `#/${page.id}/pairs` }, "Pairs at a glance") : null,
    h("a", { href: `#/${page.id}/sources` }, "Sources"));
  return h("div", { class: "page" },
    h("h1", {}, page.title),
    overviewLabel(page),
    ...page.intro.map((p) => para(p, genes)),
    toc,
    page.id === "healthy-lung" ? h("section", { class: "diagram", id: `${page.id}--tissue` },
      h("h2", {}, "The cells in the lung tissue"),
      h("p", { class: "muted" }, "Click a cell to see what it is; double-click to open its card."),
      h("div", { "data-island": "tissue" }, h("p", { class: "loading" }, "Loading the diagram…"))) : null,
    figureStrip(page),
    drugsTable(page),
    pairsTable(page),
    ...page.sections.map((s) => section(page, s, genes)),
    namesTable(page),
    sourcesList(page));
}

export function homePage(index: Index) {
  const have = new Map(index.pages.map((p) => [p.id, p]));
  const nMarkers = index.pages.length;
  return h("div", { class: "page" },
    h("section", { class: "hero" },
      h("h1", {}, "IPF Studio"),
      h("p", { class: "lede" }, "A guide to the biology of idiopathic pulmonary fibrosis, summarised from open-access atlases and reviews."),
      h("p", { class: "muted" },
        "Each page is an overview of a handful of papers listed at its foot; open “Source text” on any card to read the passages it rests on. ",
        "Most cards are human findings; a card that rests on mouse or other models says so in its species tag.")),
    h("div", { class: "topics" }, ...TOPICS.map((t) => {
      const p = have.get(t.id);
      const ready = !t.planned && (p || (t.id === "markers" && nMarkers > 0));
      const meta = p ? `${p.n_items} ${["pathways", "drugs", "mechanisms", "communication"].includes(t.id) ? "cards" : "cell types and states"} · ${p.n_sources} sources` : t.id === "markers" && ready ? "Built from the cell pages" : "Planned";
      const body = [h("h2", {}, t.title), h("p", {}, t.blurb), h("p", { class: "meta" }, meta)];
      return ready ? h("a", { class: "topic", href: `#/${t.id}` }, ...body) : h("div", { class: "topic planned", "aria-disabled": "true" }, ...body);
    })));
}

export function markersPage(genes: GeneIndex, gene: string) {
  const all = Object.keys(genes).sort((a, b) => a.localeCompare(b));
  const ROLE_ORDER = ["marker", "key gene", "ligand", "receptor"];
  const input = h("input", { type: "search", placeholder: "Filter by gene or card, e.g. KRT17, SPP1 or macrophage", value: gene, "aria-label": "Filter" });
  const tbody = h("tbody");
  const shown = h("p", { class: "muted" });
  const render = () => {
    const q = input.value.trim().toLowerCase();
    const exact = all.find((g) => g.toLowerCase() === q);
    const hit = exact ? [exact] : all.filter((g) => !q || g.toLowerCase().includes(q) || genes[g].some((e) => e.label.toLowerCase().includes(q)));
    shown.textContent = `${hit.length} of ${all.length} genes`;
    tbody.replaceChildren(...hit.map((g) => {
      const entries = [...genes[g]].sort((a, b) => ROLE_ORDER.indexOf(a.role) - ROLE_ORDER.indexOf(b.role));
      return h("tr", {},
        h("td", {}, h("code", { class: "gene" }, g)),
        h("td", {}, ...entries.flatMap((e, i) => [i ? h("br") : null,
          h("span", { class: "role" }, e.role), " ",
          h("a", { href: `#/${e.page}/${e.id}` }, e.label), " ",
          h("span", { class: `tag tag-${e.page}` }, PAGE_TITLES[e.page] ?? e.page)])));
    }));
  };
  input.addEventListener("input", render);
  render();
  return h("div", { class: "page" },
    h("h1", {}, "Genes"),
    h("p", { class: "overview-label" }, h("span", { class: "pill" }, "Overview"),
      " Every gene named on a card across the site, and the role it plays there: a marker used to recognise a cell, a key gene in a pathway or mechanism, or a ligand or receptor. Few markers are exclusive to one cell type."),
    h("label", { class: "filter" }, input), shown,
    h("div", { class: "scroll" }, h("table", { class: "markers-table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Gene"), h("th", {}, "Where it appears"))), tbody)));
}
