// Drawing coordinates for the tissue schematic (viewBox units). Pure layout: which card goes
// in which zone is decided only by data/overview/tissue-layout.json (exact `location` strings).

export const VIEW = { w: 1240, h: 690 };
export const STEP = 28; // spacing between cell glyphs

// Airway: a tube that tapers from the proximal (pseudostratified) segment to the bronchiole.
export const AIR = {
  cy: 262, x0: 20, taperFrom: 440, x1: 720, duct1: 820,
  lumen: 56, epi: 94, lamina: 102, muscle: 122, wall: 140,
};
/** Airway scale factor along x: 1 in the proximal segment, 0.5 at the bronchiole end. */
export function airScale(x: number): number {
  if (x <= AIR.taperFrom) return 1;
  if (x >= AIR.x1) return 0.5;
  return 1 - 0.5 * ((x - AIR.taperFrom) / (AIR.x1 - AIR.taperFrom));
}

export const ALV = { cx: 1020, cy: 262, r: 66, ringR: 126, ringN: 10, ringSize: 41 };
export const ALV_HULL = { x: 828, y: 64, w: 398, h: 400 };
export const VES = {
  artery: { cy: 522, half: 17, end: 800 },
  vein: { cy: 584, half: 19, end: 860 },
  lymph: { cy: 642, half: 8, end: 820 },
  adventitia: { x: 14, y: 490, w: 548, h: 124 },
};

export interface ZoneGeom {
  /** Centre of the glyph grid. */
  x: number;
  y: number;
  cols: number;
  /** Explicit glyph positions, used before falling back to the grid. */
  points?: [number, number][];
  label: { x: number; y: number; anchor: "start" | "middle" | "end"; size?: number };
  /** Optional leader line from the label to the glyph group. */
  leader?: [number, number, number, number];
}

const capAt = (deg: number, r = 92): [number, number] => [
  Math.round(ALV.cx + r * Math.cos((deg * Math.PI) / 180)),
  Math.round(ALV.cy + r * Math.sin((deg * Math.PI) / 180)),
];

const epiY = (x: number, side: -1 | 1) => AIR.cy + side * ((AIR.lumen + AIR.epi) / 2) * airScale(x);

export const ZONE_GEOM: Record<string, ZoneGeom> = {
  "proximal-airway": { x: 230, y: epiY(230, -1), cols: 8, label: { x: 230, y: 268, anchor: "middle" } },
  "airway-wall": { x: 230, y: AIR.cy + (AIR.lamina + AIR.muscle) / 2, cols: 4, label: { x: 230, y: 432, anchor: "middle" } },
  "distal-airway": { x: 525, y: epiY(525, -1), cols: 4, label: { x: 545, y: 267, anchor: "middle", size: 18 } },
  "preterminal-bronchiole": { x: 668, y: epiY(668, 1), cols: 3, label: { x: 668, y: 392, anchor: "middle", size: 18 } },
  "airways-unspecified": { x: 380, y: 40, cols: 4, label: { x: 402, y: 45, anchor: "start", size: 18 } },
  "around-bronchi": { x: 230, y: 103, cols: 4, label: { x: 40, y: 82, anchor: "start", size: 18 } },
  "alveolar-duct": { x: 770, y: 218, cols: 3, label: { x: 770, y: 332, anchor: "middle", size: 18 } },
  "alveoli": { x: ALV.cx, y: ALV.cy, cols: 4, label: { x: 935, y: 502, anchor: "start", size: 18 }, leader: [1000, 485, 1014, 292] },
  "alveolar-region": { x: 884, y: ALV_HULL.y, cols: 3, label: { x: 920, y: ALV_HULL.y + 5, anchor: "start", size: 18 } },
  "alveolar-capillaries": { x: 0, y: 0, cols: 2, points: [capAt(-18), capAt(-54)], label: { x: 1225, y: 46, anchor: "end", size: 18 }, leader: [1150, 52, 1112, 220] },
  "arteries": { x: 650, y: VES.artery.cy, cols: 3, label: { x: 620, y: VES.artery.cy + 5, anchor: "end", size: 18 } },
  "veins": { x: 650, y: VES.vein.cy, cols: 3, label: { x: 620, y: VES.vein.cy + 5, anchor: "end", size: 18 } },
  "lymphatics": { x: 650, y: VES.lymph.cy, cols: 3, label: { x: 620, y: VES.lymph.cy + 4, anchor: "end", size: 15 } },
  "adventitia": { x: 330, y: 553, cols: 3, label: { x: 352, y: 558, anchor: "start", size: 18 } },
  "proximal-vessels": { x: 70, y: 553, cols: 3, label: { x: 106, y: 558, anchor: "start", size: 18 } },
  "vessels": { x: 712, y: 553, cols: 3, label: { x: 734, y: 558, anchor: "start", size: 18 } },
};

/** Glyph centres for n cells in a zone: explicit points first, then a centred grid. */
export function slots(g: ZoneGeom, n: number): [number, number][] {
  const out: [number, number][] = [...(g.points ?? [])].slice(0, n);
  const rest = n - out.length;
  if (rest <= 0) return out;
  const cols = Math.min(g.cols, rest);
  const rows = Math.ceil(rest / cols);
  for (let i = 0; i < rest; i++) {
    const r = Math.floor(i / cols);
    const inRow = r === rows - 1 ? rest - r * cols : cols;
    const c = i % cols;
    out.push([g.x + (c - (inRow - 1) / 2) * STEP, g.y + (r - (rows - 1) / 2) * STEP]);
  }
  return out;
}
