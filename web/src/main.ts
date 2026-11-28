import "./style.css";
import { h } from "./dom";
import { homePage, markersPage, setDiagrams, topicPage } from "./pages";
import { buildSearchIndex, searchPage } from "./search";
import { TOPICS } from "./topics";
import type { TissueLayout } from "./diagrams/tissue/types";
import type { DiagramSpec } from "./diagrams/pathway/types";
import type { GeneIndex, Index, Page } from "./types";

async function load<T>(path: string): Promise<T> {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.json() as Promise<T>;
}

function searchBox(query: string) {
  const input = h("input", { type: "search", name: "q", value: query, placeholder: "Search  ( / )",
    "aria-label": "Search the site", autocomplete: "off", spellcheck: "false" });
  // Typing on the results page updates them live; elsewhere, Enter opens the results page.
  input.addEventListener("input", () => {
    if (location.hash.startsWith("#/search")) location.replace(`#/search?q=${encodeURIComponent(input.value)}`);
  });
  const form = h("form", { class: "search", role: "search" }, input);
  form.addEventListener("submit", (e) => { e.preventDefault(); location.hash = `#/search?q=${encodeURIComponent(input.value)}`; });
  return form;
}

function shell(index: Index, current: string, body: Node, query = "") {
  const nav = h("nav", { class: "nav", "aria-label": "Topics" },
    h("a", { href: "#/", class: current === "" ? "on" : undefined }, "Home"),
    ...TOPICS.filter((t) => !t.planned && (index.pages.some((p) => p.id === t.id) || t.id === "markers"))
      .map((t) => h("a", { href: `#/${t.id}`, class: current === t.id ? "on" : undefined }, t.title)));
  return [
    h("header", { class: "top" }, h("div", { class: "wrap bar" },
      h("a", { class: "brand", href: "#/" }, "IPF Studio"), nav, searchBox(query))),
    h("main", { class: "wrap" }, body),
    h("footer", { class: "wrap foot" },
      h("p", {}, "Last updated ", h("time", { datetime: index.generated_on }, index.generated_on),
        ". Summaries of open-access literature; see the sources on each page. A research resource, not medical advice.")),
  ];
}

async function start() {
  const root = document.getElementById("app")!;
  const index = await load<Index>("./data/overview/index.json");
  const pages = new Map<string, Page>();
  await Promise.all(index.pages.map(async (p) => pages.set(p.id, await load<Page>(`./data/overview/${p.id}.json`))));
  const genes = await load<GeneIndex>("./data/overview/genes.json");
  const tissueLayout = await load<TissueLayout>("./data/overview/tissue-layout.json").catch(() => null);
  const specs = new Map<string, DiagramSpec>();
  setDiagrams(index.diagrams ?? []);
  await Promise.all((index.diagrams ?? []).map(async (d) =>
    specs.set(d.id, await load<DiagramSpec>(`./data/overview/diagrams/${d.id}.json`))));
  let unmounts: (() => void)[] = [];
  // React diagrams live in placeholders the page leaves ([data-island]); mounted after each render.
  // Diagram code is loaded only on pages that show a diagram, keeping the first load light.
  let renderId = 0;
  const mountIslands = async (page: Page | undefined) => {
    const mine = ++renderId;
    for (const el of document.querySelectorAll<HTMLElement>("[data-island]")) {
      if (el.dataset.island === "tissue" && page && tissueLayout) {
        const { mountTissue } = await import("./diagrams/tissue/mount");
        if (mine === renderId && el.isConnected) unmounts.push(mountTissue(el, page, tissueLayout));
      } else if (el.dataset.island === "pathway") {
        const spec = specs.get(el.dataset.spec ?? "");
        if (!spec) {
          el.replaceChildren(h("p", { class: "muted" }, "This diagram did not pass its source check and is not shown."));
          continue;
        }
        const { mountPathway } = await import("./diagrams/pathway/mount");
        if (mine === renderId && el.isConnected) unmounts.push(mountPathway(el, spec));
      }
    }
  };

  const docs = buildSearchIndex(pages, genes);
  document.addEventListener("keydown", (e) => {
    const el = e.target as HTMLElement;
    if (e.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) && !el.isContentEditable) {
      e.preventDefault();
      document.querySelector<HTMLInputElement>(".search input")?.focus();
    }
  });

  const route = async () => {
    const raw = location.hash.replace(/^#\/?/, "");
    const [path, query = ""] = raw.split("?");
    const [id = "", anchor] = path.split("/");
    let body: Node;
    const q = id === "search" ? new URLSearchParams(query).get("q") ?? "" : "";
    if (id === "search") body = searchPage(docs, q);
    else if (id === "markers") body = markersPage(genes, new URLSearchParams(query).get("gene") ?? "");
    else if (pages.has(id)) body = topicPage(pages.get(id)!);
    else body = homePage(index);
    unmounts.forEach((u) => u());
    unmounts = [];
    root.replaceChildren(...shell(index, pages.has(id) || id === "markers" || id === "search" ? id : "", body, q));
    await mountIslands(pages.get(id));
    const title = id === "search" ? (q ? `“${q}”` : "Search") : id === "markers" ? "Genes" : pages.get(id)?.title;
    document.title = title ? `${title} · IPF Studio` : "IPF Studio";
    if (id === "search") {  // keep typing where you were after the page re-renders
      const input = document.querySelector<HTMLInputElement>(".search input")!;
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
      window.scrollTo(0, 0);
      return;
    }
    const target = anchor ? document.getElementById(`${id}--${anchor}`) : null;
    if (target) {
      target.scrollIntoView({ block: "start" });
      target.classList.add("flash");
      setTimeout(() => target.classList.remove("flash"), 1600);
    } else window.scrollTo(0, 0);
  };
  window.addEventListener("hashchange", () => void route());
  await route();
}

start().catch((e: unknown) => {
  document.getElementById("app")!.replaceChildren(
    h("main", { class: "wrap" }, h("h1", {}, "IPF Studio"),
      h("p", { class: "error" }, `Could not load the site content (${String(e)}). Run \`uv run python -m pipeline.overview export\`, then \`npm run data\`.`)));
});
