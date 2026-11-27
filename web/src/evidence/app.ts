// Set aside 2026-11-27 (see DECISIONS.md): the claim-level evidence browser. Not routed in the
// site; kept so it can return as an "Evidence" tab.


import { card } from "./card";
import { h } from "../dom";
import { EVIDENCE, SPECIES, STATUS, STATUS_ORDER } from "./labels";
import type { Claim, Meta, Status } from "./types";

interface Filters { q: string; status: Set<Status>; evidence: string; species: string; source: string }

const sourceKey = (c: Claim) =>
  c.source.pmid ? `pmid:${c.source.pmid}` : c.source.doi ? `doi:${c.source.doi}` : String(c.source.url);

function sourceLabel(key: string, claims: Claim[]) {
  const c = claims.find((x) => sourceKey(x) === key);
  const s = c?.source;
  return s ? [s.first_author, s.year, s.journal].filter(Boolean).join(" ") || key : key;
}

function matches(c: Claim, f: Filters) {
  if (!f.status.has(c.verification_status)) return false;
  if (f.evidence && c.evidence_class !== f.evidence) return false;
  if (f.species && c.species !== f.species) return false;
  if (f.source && sourceKey(c) !== f.source) return false;
  if (f.q) {
    const hay = [c.statement, c.supporting_quote ?? "", ...c.entities.flatMap((e) => [e.label, e.id, e.source_label ?? ""])]
      .join(" ").toLowerCase();
    if (!f.q.toLowerCase().split(/\s+/).every((t) => hay.includes(t))) return false;
  }
  return true;
}

function select(label: string, options: [string, string][], onChange: (v: string) => void) {
  const s = h("select", { "aria-label": label },
    h("option", { value: "" }, `All ${label.toLowerCase()}`),
    ...options.map(([v, t]) => h("option", { value: v }, t)));
  s.addEventListener("change", () => onChange(s.value));
  return h("label", { class: "field" }, h("span", {}, label), s);
}

function app(claims: Claim[], meta: Meta) {
  const root = document.getElementById("app")!;
  const f: Filters = { q: "", status: new Set(STATUS_ORDER), evidence: "", species: "", source: "" };
  const count = (st: Status) => claims.filter((c) => c.verification_status === st).length;
  const sorted = [...claims].sort((a, b) =>
    STATUS_ORDER.indexOf(a.verification_status) - STATUS_ORDER.indexOf(b.verification_status) ||
    a.statement.localeCompare(b.statement));

  const list = h("div", { class: "claims", "aria-live": "polite" });
  const shown = h("p", { class: "shown" });
  const render = () => {
    const hits = sorted.filter((c) => matches(c, f));
    shown.textContent = `Showing ${hits.length} of ${claims.length} claims`;
    list.replaceChildren(...(hits.length ? hits.map(card) : [h("p", { class: "empty" }, "No claims match these filters.")]));
  };

  const statusChips = STATUS_ORDER.map((st) => {
    const b = h("button", { type: "button", class: `chip status-${st}`, "aria-pressed": "true", title: STATUS[st].help },
      h("span", { class: "icon", "aria-hidden": "true" }, STATUS[st].icon), `${STATUS[st].label} `, h("b", {}, String(count(st))));
    b.addEventListener("click", () => {
      f.status.has(st) ? f.status.delete(st) : f.status.add(st);
      b.setAttribute("aria-pressed", String(f.status.has(st)));
      render();
    });
    return b;
  });

  const search = h("input", { type: "search", placeholder: "Search statements, quotes, genes, drugs…", "aria-label": "Search" });
  search.addEventListener("input", () => { f.q = search.value.trim(); render(); });

  const present = <T extends string>(get: (c: Claim) => T) => [...new Set(claims.map(get))];
  const evOpts = present((c) => c.evidence_class).map((k) => [k, EVIDENCE[k]?.label ?? k] as [string, string]);
  const spOpts = present((c) => c.species).map((k) => [k, SPECIES[k] ?? k] as [string, string]);
  const srcOpts = present(sourceKey).map((k) => [k, sourceLabel(k, claims)] as [string, string]);

  root.replaceChildren(
    h("header", { class: "top" },
      h("div", { class: "wrap" },
        h("h1", {}, "IPF Studio"),
        h("p", { class: "tagline" }, "Every claim traced to its source."),
        h("p", { class: "updated" }, "Last updated ", h("time", { datetime: meta.generated_on }, meta.generated_on),
          ` · ${meta.n_claims} claims from ${meta.n_sources} source${meta.n_sources === 1 ? "" : "s"}`))),
    h("main", { class: "wrap" },
      h("section", { class: "intro" },
        h("p", {},
          "Each card is one claim about idiopathic pulmonary fibrosis, with the verbatim quote it rests on and a link to the primary source. ",
          "Claims are drafted by one language model and checked by a second model from a different family, which re-reads the cached source without seeing the draft. ",
          "Claims that failed or could not be checked are shown, labelled, not hidden."),
        h("p", { class: "scope" },
          "Early build: the evidence so far comes from a small number of papers, so this is not a survey of the field. ",
          "Human and mouse findings are separate claims and are never combined.")),
      h("section", { class: "filters", "aria-label": "Filters" },
        h("div", { class: "chips" }, ...statusChips),
        h("div", { class: "row" },
          h("label", { class: "field grow" }, h("span", {}, "Search"), search),
          select("Evidence", evOpts, (v) => { f.evidence = v; render(); }),
          select("Species", spOpts, (v) => { f.species = v; render(); }),
          srcOpts.length > 1 ? select("Sources", srcOpts, (v) => { f.source = v; render(); }) : null)),
      shown,
      list),
    h("footer", { class: "wrap foot" },
      h("p", {}, "Last updated ", h("time", { datetime: meta.generated_on }, meta.generated_on),
        ` · schema ${meta.schema_version} · verification runs: ${meta.verification_runs.join(", ") || "none"}`),
      h("p", {}, "A research resource, not medical advice.")),
  );
  render();
}

async function load<T>(path: string): Promise<T> {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.json() as Promise<T>;
}

Promise.all([load<Claim[]>("./data/evidence.json"), load<Meta>("./data/meta.json")])
  .then(([claims, meta]) => app(claims, meta))
  .catch((e: unknown) => {
    document.getElementById("app")!.replaceChildren(
      h("main", { class: "wrap" }, h("h1", {}, "IPF Studio"),
        h("p", { class: "error" }, `Could not load the evidence export (${String(e)}). Run \`npm run data\` after \`uv run python -m pipeline.store --export\`.`)));
  });
