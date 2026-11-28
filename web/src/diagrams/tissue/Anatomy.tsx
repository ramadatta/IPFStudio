// Static tissue drawing. Layout only: it carries no labels and makes no claims; zone labels
// and cells are drawn on top by TissueDiagram from the cards' own location text.
import { AIR, ALV, ALV_HULL, VES, VIEW, airScale } from "./geometry";

function tube(half: number, x0 = AIR.x0, x1 = AIR.x1): string {
  const xs: number[] = [];
  for (let x = x0; x < x1; x += 20) xs.push(x);
  xs.push(x1);
  const top = xs.map((x) => `${x},${(AIR.cy - half * airScale(x)).toFixed(1)}`);
  const bot = xs.reverse().map((x) => `${x},${(AIR.cy + half * airScale(x)).toFixed(1)}`);
  return `M${top.join(" L")} L${bot.join(" L")} Z`;
}

function epithelialStripes(): string {
  const d: string[] = [];
  for (let x = AIR.x0 + 6; x < AIR.x1; x += 9) {
    const s = airScale(x);
    for (const side of [-1, 1]) {
      const a = AIR.cy + side * AIR.lumen * s;
      const b = AIR.cy + side * AIR.epi * s;
      d.push(`M${x},${a.toFixed(1)} L${x},${b.toFixed(1)}`);
    }
  }
  return d.join(" ");
}

function vessel(cy: number, half: number, end: number, rise: number, x0 = AIR.x0): string {
  // runs right, then bends up into the alveolar region
  if (rise === 0) return `M${x0},${cy - half} L${end},${cy - half} A${half},${half} 0 0 1 ${end},${cy + half} L${x0},${cy + half} Z`;
  const c = end + 40;
  return `M${x0},${cy - half} L${end},${cy - half} Q${c - half},${cy - half} ${c - half},${cy - rise} ` +
    `L${c + half},${cy - rise} Q${c + half},${cy + half} ${end},${cy + half} L${x0},${cy + half} Z`;
}

export function ringAlveoli(): { x: number; y: number; r: number }[] {
  const out = [];
  for (let k = 0; k < ALV.ringN; k++) {
    const a = (k * 2 * Math.PI) / ALV.ringN;
    out.push({ x: ALV.cx + ALV.ringR * Math.cos(a), y: ALV.cy + ALV.ringR * Math.sin(a), r: ALV.ringSize });
  }
  return out;
}

export function Anatomy() {
  const alveoli = [{ x: ALV.cx, y: ALV.cy, r: ALV.r }, ...ringAlveoli()];
  const ductBumps = [742, 772, 802];
  return (
    <g className="tx-anatomy" aria-hidden="true">
      <rect className="tx-bg" x={0} y={0} width={VIEW.w} height={VIEW.h} rx={14} />

      {/* bronchial vessels running along the airway */}
      <path className="tx-bv-a" d={`M40,98 C140,90 220,106 320,97 S420,92 430,99`} />
      <path className="tx-bv-v" d={`M40,109 C150,116 230,102 330,110 S420,114 430,108`} />

      {/* alveolar region outline */}
      <rect className="tx-hull" x={ALV_HULL.x} y={ALV_HULL.y} width={ALV_HULL.w} height={ALV_HULL.h} rx={60} />

      {/* airway: wall, smooth muscle, lamina, epithelium, lumen */}
      <path className="tx-wall" d={tube(AIR.wall)} />
      <path className="tx-muscle" d={tube(AIR.muscle)} />
      <path className="tx-lamina" d={tube(AIR.lamina)} />
      <path className="tx-epi" d={tube(AIR.epi)} />
      <path className="tx-epi-stripe" d={epithelialStripes()} />
      <path className="tx-lumen" d={tube(AIR.lumen, AIR.x0, AIR.duct1 + 30)} />
      <ellipse className="tx-cut" cx={AIR.x0} cy={AIR.cy} rx={10} ry={AIR.wall} />
      <ellipse className="tx-cut-lumen" cx={AIR.x0} cy={AIR.cy} rx={5} ry={AIR.lumen} />

      {/* alveolar duct: lumen lined by alveolar openings */}
      {ductBumps.map((x) => (
        <g key={x}>
          <circle className="tx-alv" cx={x} cy={AIR.cy - 40} r={14} />
          <circle className="tx-alv" cx={x} cy={AIR.cy + 40} r={14} />
        </g>
      ))}

      {/* alveoli with their capillary rings */}
      {alveoli.map((a, i) => (
        <g key={i}>
          <circle className="tx-cap" cx={a.x} cy={a.y} r={a.r + 5} />
          <circle className="tx-alv" cx={a.x} cy={a.y} r={a.r} />
        </g>
      ))}

      {/* artery, vein and lymphatic running alongside, with adventitia around the vessels */}
      <rect className="tx-adv" x={VES.adventitia.x} y={VES.adventitia.y} width={VES.adventitia.w} height={VES.adventitia.h} rx={40} />
      <path className="tx-lymph" d={vessel(VES.lymph.cy, VES.lymph.half, VES.lymph.end, 0)} />
      <path className="tx-vein" d={vessel(VES.vein.cy, VES.vein.half, VES.vein.end, VES.vein.cy - 440)} />
      <path className="tx-artery" d={vessel(VES.artery.cy, VES.artery.half, VES.artery.end, VES.artery.cy - 430)} />
    </g>
  );
}
