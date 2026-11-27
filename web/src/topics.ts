// The site's topic map. Pages marked `planned` have no content yet and are shown as such;
// CLAUDE.md prefers honest stubs over thin content.
export interface Topic { id: string; title: string; blurb: string; planned?: boolean }

export const TOPICS: Topic[] = [
  { id: "healthy-lung", title: "Healthy lung cell types",
    blurb: "The epithelial, endothelial, stromal and immune cells of the normal human lung, and how to recognise them." },
  { id: "ipf-cell-states", title: "Disease cell states in IPF",
    blurb: "Cells that appear, expand or disappear in fibrotic lungs, from aberrant basaloid cells to pathological fibroblasts." },
  { id: "markers", title: "Genes",
    blurb: "Every gene named on this site in one searchable index: the cells it marks, the pathways and signals it takes part in." },
  { id: "mechanisms", title: "Mechanisms",
    blurb: "Repeated epithelial injury and failed repair, ageing and senescence, genetic risk, inflammation, matrix stiffness, and the limits of mouse models." },
  { id: "pathways", title: "Signalling pathways",
    blurb: "TGF-β, WNT and Notch: how each pathway works, what changes in IPF, and which drugs target it." },
  { id: "communication", title: "Cell–cell communication",
    blurb: "Who signals to whom: ligand–receptor pairs between epithelium, fibroblasts, macrophages and endothelium." },
  { id: "drugs", title: "Drugs and trials",
    blurb: "Approved, trialled and failed drugs, and where in the disease each one acts." },
];
