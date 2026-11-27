// Site-wide search over everything already loaded: cards, section intros, page intros and
// the gene index. Runs in the browser; there is no server. Results only point at content
// the site already shows, so search adds no new statements.
import { h } from "./dom";
import { PAGE_TITLES } from "./pages";
import type { GeneIndex, Item, Page } from "./types";

interface Field { text: string; weight: number }
interface Doc {
  href: string;
  title: string;
  page: string;
  where: string; // section title, or "Page introduction"
  species?: string;
  fields: Field[];
  norm: string; // all fields, normalised, for the "every term matches" test
  squashed: string;
}

// 'TGF-β', 'TGF-beta', 'TGFB' and 'tgf b' should all find each other.
function norm(s: string): string {
  return s.toLowerCase().normalize("NFKD")
    .replace(/β/g, "b").replace(/α/g, "a").replace(/γ/g, "g").replace(/κ/g, "k")
    .replace(/(?<=[a-z0-9]-?)beta\b/g, "b").replace(/(?<=[a-z0-9]-?)alpha\b/g, "a")
    .replace(/[^a-z0-9+]+/g, " ").trim();
}
const squash = (s: string) => s.replace(/ /g, "");

function itemFields(it: Item): Field[] {
  const f: Field[] = [{ text: it.name, weight: 12 }];
  const names = [...(it.aliases ?? []), ...it.atlas_labels.map((l) => l.label)];
  if (names.length) f.push({ text: names.join(" · "), weight: 8 });
  const genes = [...it.markers, ...(it.key_genes ?? []), it.ligand ?? "", it.receptor ?? ""].filter(Boolean);
  if (genes.length) f.push({ text: genes.join(" "), weight: 6 });
  for (const k of ["target", "drug_class", "sender", "receiver", "group"] as const)
    if (it[k]) f.push({ text: String(it[k]), weight: 4 });
  for (const k of ["summary", "changes_in_ipf", "location", "outcome", "status_in_sources", "uncertainty", "naming_note", "placement_note"] as const)
    if (it[k]) f.push({ text: String(it[k]), weight: 1 });
  for (const k of ["drugs", "pathways", "related_healthy"] as const)
    if (it[k]?.length) f.push({ text: it[k]!.join(" · "), weight: 2 });
  return f;
}

function doc(d: Omit<Doc, "norm" | "squashed">): Doc {
  const n = norm(d.fields.map((f) => f.text).join(" \n "));
  return { ...d, norm: ` ${n} `, squashed: squash(n) };
}

export function buildSearchIndex(pages: Map<string, Page>, genes: GeneIndex): Doc[] {
  const docs: Doc[] = [];
  for (const page of pages.values()) {
    if (page.intro.length)
      docs.push(doc({ href: `#/${page.id}`, title: page.title, page: page.id, where: "Page introduction",
        fields: [{ text: page.title, weight: 10 }, { text: page.intro.map((p) => p.text).join(" "), weight: 1 }] }));
    for (const s of page.sections) {
      if (s.intro?.length)
        docs.push(doc({ href: `#/${page.id}/${s.id}`, title: s.title, page: page.id, where: "Section introduction",
          fields: [{ text: s.title, weight: 10 }, { text: s.intro.map((p) => p.text).join(" "), weight: 1 }] }));
      for (const it of s.items)
        docs.push(doc({ href: `#/${page.id}/${it.id}`, title: it.name, page: page.id, where: s.title,
          species: it.species, fields: itemFields(it) }));
    }
  }
  for (const [g, uses] of Object.entries(genes))
    docs.push(doc({ href: `#/markers?gene=${encodeURIComponent(g)}`, title: g, page: "markers",
      where: `Gene · named on ${uses.length} card${uses.length === 1 ? "" : "s"}`, fields: [{ text: g, weight: 14 }] }));
  return docs;
}

function termHits(term: string, text: string): number {
  // whole-word start match scores more than a match inside a word
  if (` ${text} `.includes(` ${term} `)) return 3;
  if (` ${text}`.includes(` ${term}`)) return 2;
  return text.includes(term) || squash(text).includes(term) ? 1 : 0;
}

export function search(docs: Doc[], query: string, limit = 60) {
  const terms = norm(query).split(" ").filter((t) => t.length > 0);
  if (!terms.length) return [];
  const out: { d: Doc; score: number }[] = [];
  for (const d of docs) {
    // every term must appear somewhere ('tgfb' also matches 'tgf b' via the squashed text)
    if (!terms.every((t) => d.norm.includes(t) || d.squashed.includes(t))) continue;
    let score = 0;
    for (const f of d.fields) {
      const n = norm(f.text);
      for (const t of terms) score += f.weight * termHits(t, n);
    }
    if (squash(norm(d.title)) === terms.join("")) score += 100; // exact name or gene ('TGFB' = 'TGF-β')
    out.push({ d, score });
  }
  return out.sort((a, b) => b.score - a.score || a.d.title.localeCompare(b.d.title)).slice(0, limit);
}

/** A short passage around the first match, with matches marked. Text nodes only. */
function snippet(d: Doc, query: string): (Node | string)[] {
  const terms = query.trim().split(/\s+/).filter((t) => t.length > 1)
    .map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
      .replace(/-?(?:beta|β)/gi, "-?(?:β|beta)").replace(/-?(?:alpha|α)/gi, "-?(?:α|alpha)"));
  const body = d.fields.filter((f) => f.weight <= 2).map((f) => f.text).join(" … ")
    || d.fields.slice(1).map((f) => f.text).join(" · ");
  if (!body) return [];
  if (!terms.length) return [body.slice(0, 180)];
  const re = new RegExp(terms.join("|"), "gi");
  const first = body.search(re);
  const start = first > 70 ? body.lastIndexOf(" ", first - 60) + 1 : 0;
  let text = body.slice(start, start + 220);
  if (start + 220 < body.length) text = text.slice(0, text.lastIndexOf(" ")) + " …";
  if (start > 0) text = "… " + text;
  const out: (Node | string)[] = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    const i = m.index ?? 0;
    if (i > last) out.push(text.slice(last, i));
    out.push(h("mark", {}, m[0]));
    last = i + m[0].length;
  }
  out.push(text.slice(last));
  return out;
}

const SPECIES: Record<string, string> = { human: "Human", mouse: "Mouse", rat: "Rat", in_vitro_human: "Human cells in vitro" };

export function searchPage(docs: Doc[], query: string) {
  const q = query.trim();
  const hits = search(docs, q);
  const intro = q
    ? `${hits.length === 60 ? "Top 60" : hits.length} result${hits.length === 1 ? "" : "s"} for “${q}”`
    : "Type in the search box above: a cell type, gene, drug, pathway or mechanism.";
  return h("div", { class: "page" },
    h("h1", {}, "Search"),
    h("p", { class: "muted" }, intro),
    q && !hits.length ? h("p", {}, "Nothing on the site matches every word. Try fewer words, or a gene symbol such as ",
      h("a", { href: "#/search?q=SPP1" }, "SPP1"), ".") : null,
    h("ol", { class: "results" }, ...hits.map(({ d }) => h("li", {},
      h("a", { class: "res-title", href: d.href }, d.page === "markers" ? h("code", { class: "gene" }, d.title) : d.title),
      h("div", { class: "res-meta" },
        h("span", { class: `tag tag-${d.page}` }, d.page === "markers" ? "Genes" : PAGE_TITLES[d.page] ?? d.page),
        " ", d.where,
        d.species && d.species !== "human" ? h("span", { class: "species-flag" }, SPECIES[d.species] ?? d.species) : null),
      d.page === "markers" ? null : h("p", { class: "res-snip" }, ...snippet(d, q))))));
}
