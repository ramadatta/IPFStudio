// Figures from the source papers: a thumbnail on the card, a strip per page, and a lightbox
// with the verbatim legend, licence and credit. Images are the papers' own, resized only.
import { h } from "./dom";
import type { Figure, Page } from "./types";

const SPECIES: Record<string, string> = {
  mouse: "Mouse", human_and_mouse: "Human and mouse", human_cells_in_vitro: "Human cells in vitro",
};

function credit(f: Figure) {
  const pmc = f.pmcid ? `https://pmc.ncbi.nlm.nih.gov/articles/${f.pmcid}/` : `https://pubmed.ncbi.nlm.nih.gov/${f.pmid}/`;
  return h("p", { class: "fig-credit" }, f.credit, " · ",
    f.licence_url ? h("a", { href: f.licence_url, target: "_blank", rel: "noopener noreferrer" }, f.licence) : f.licence,
    " · ", h("a", { href: pmc, target: "_blank", rel: "noopener noreferrer" }, "View in paper"));
}

let dialog: HTMLDialogElement | null = null;

export function openFigure(f: Figure, context?: string) {
  if (!dialog) {
    dialog = h("dialog", { class: "lightbox", "aria-label": "Figure" });
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog!.close(); });
    document.body.append(dialog);
  }
  const species = SPECIES[f.species];
  dialog.replaceChildren(
    h("form", { method: "dialog", class: "lb-close" }, h("button", { "aria-label": "Close" }, "×")),
    h("div", { class: "lb-body" },
      h("a", { href: f.src, target: "_blank", rel: "noopener noreferrer", title: "Open full size" },
        h("img", { src: f.src, width: String(f.width), height: String(f.height), alt: `${f.label} ${f.caption.split(". ")[0]}` })),
      h("div", { class: "lb-text" },
        context ? h("p", { class: "lb-context" }, "Illustrates: ", context) : null,
        h("p", { class: "lb-label" }, f.label, species ? h("span", { class: "species-flag" }, species) : null),
        f.parts > 1 ? h("p", { class: "muted" }, `This figure has ${f.parts} image parts; the first is shown. The full figure is in the paper.`) : null,
        h("p", { class: "lb-caption" }, f.caption),
        credit(f),
        h("p", { class: "muted small" }, "Figure and legend reproduced unchanged from the source paper under its open-access licence (resized only)."))));
  dialog.showModal();
}

export function figureThumbs(figs: Figure[] | undefined, context: string) {
  if (!figs?.length) return null;
  return h("div", { class: "card-figs" }, ...figs.map((f) => {
    const species = SPECIES[f.species];
    const btn = h("button", { type: "button", class: "fig-thumb", title: `${f.label}: open with legend` },
      h("img", { src: f.thumb, width: String(f.thumb_width), height: String(f.thumb_height), loading: "lazy",
        alt: `${f.label} ${f.caption.split(". ")[0]}` }));
    btn.addEventListener("click", () => openFigure(f, context));
    return h("figure", {}, btn,
      h("figcaption", {}, h("strong", {}, f.label.replace(/\.$/, "")), " · ", f.credit.replace(/^.*? from /, ""),
        species ? h("span", { class: "species-flag" }, species) : null));
  }));
}

/** All figures on a page, de-duplicated, each jumping to the first card it illustrates. */
export function figureStrip(page: Page) {
  const seen = new Map<string, { f: Figure; card: string; name: string }>();
  for (const s of page.sections) for (const it of s.items) for (const f of it.figures ?? [])
    if (!seen.has(f.src)) seen.set(f.src, { f, card: it.id, name: it.name });
  if (!seen.size) return null;
  return h("section", { class: "fig-strip", "aria-label": "Figures from the sources" },
    h("h2", {}, "Figures from the sources"),
    h("div", { class: "strip" }, ...[...seen.values()].map(({ f, card, name }) => {
      const btn = h("button", { type: "button", class: "fig-thumb", title: `${f.label} — ${name}` },
        h("img", { src: f.thumb, width: String(f.thumb_width), height: String(f.thumb_height), loading: "lazy",
          alt: `${f.label} ${f.caption.split(". ")[0]}` }));
      btn.addEventListener("click", () => openFigure(f, name));
      return h("figure", {}, btn, h("figcaption", {}, h("a", { href: `#/${page.id}/${card}` }, name.replace(/\s*\(.*\)$/, "")),
        h("span", { class: "muted" }, ` · ${f.credit.replace(/^.*? from /, "")}`)));
    })));
}
