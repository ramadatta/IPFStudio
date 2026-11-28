// Interactive tissue schematic for the healthy-lung page. Every cell is placed only in the
// zones whose `match` list contains its card's exact `location` text; cards without a
// location sit in a labelled tray. Click = show the cell; double-click = open its card.
import { useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { Item, Page } from "../../types";
import type { TissueLayout, TissueZone } from "./types";
import { Anatomy } from "./Anatomy";
import { VIEW, ZONE_GEOM, slots } from "./geometry";
import "./tissue.css";

interface Cell { item: Item; lineage: string; lineageTitle: string }
interface Placed { key: string; cell: Cell; zone: TissueZone; x: number; y: number }

const LINEAGE_ORDER = ["epithelial", "endothelial", "stromal", "immune"];

function firstSentence(s: string): string {
  const m = s.match(/^[\s\S]*?[.!?](?=\s+[A-Z(]|\s*$)/);
  return (m ? m[0] : s).trim();
}

export function Glyph({ lineage, x, y, className }: { lineage: string; x: number; y: number; className?: string }) {
  const cls = `tx-glyph lin-${lineage}${className ? ` ${className}` : ""}`;
  switch (lineage) {
    case "epithelial": return <rect className={cls} x={x - 10} y={y - 10} width={20} height={20} rx={5} />;
    case "endothelial": return <ellipse className={cls} cx={x} cy={y} rx={13} ry={8} />;
    case "stromal": return <path className={cls} d={`M${x},${y - 12} L${x + 12},${y} L${x},${y + 12} L${x - 12},${y} Z`} />;
    default: return <circle className={cls} cx={x} cy={y} r={10.5} />;
  }
}

function MiniGlyph({ lineage }: { lineage: string }) {
  return (
    <svg className="tx-mini" viewBox="0 0 28 28" width={18} height={18} aria-hidden="true">
      <Glyph lineage={lineage} x={14} y={14} />
    </svg>
  );
}

export function TissueDiagram({ page, layout }: { page: Page; layout: TissueLayout }) {
  const cells = useMemo<Cell[]>(() => page.sections.flatMap((s) =>
    s.items.map((item) => ({ item, lineage: s.id, lineageTitle: s.title }))), [page]);

  const lineages = useMemo(() => {
    const rank = (id: string) => { const i = LINEAGE_ORDER.indexOf(id); return i < 0 ? 99 : i; };
    return page.sections.map((s) => ({ id: s.id, title: s.title })).sort((a, b) => rank(a.id) - rank(b.id));
  }, [page]);

  // Zone membership comes only from exact location strings in the layout file.
  const { byZone, unplaced } = useMemo(() => {
    const byZone = new Map<string, Cell[]>();
    const unplaced: Cell[] = [];
    for (const c of cells) {
      const loc = c.item.location?.trim();
      const zones = loc ? layout.zones.filter((z) => z.match.includes(loc)) : [];
      if (!zones.length) unplaced.push(c);
      for (const z of zones) byZone.set(z.id, [...(byZone.get(z.id) ?? []), c]);
    }
    return { byZone, unplaced };
  }, [cells, layout]);

  const drawnZones = layout.zones.filter((z) => ZONE_GEOM[z.id] && byZone.get(z.id)?.length);
  const undrawnZones = layout.zones.filter((z) => !ZONE_GEOM[z.id] && byZone.get(z.id)?.length);

  const placed = useMemo<Placed[]>(() => drawnZones.flatMap((z) => {
    const members = byZone.get(z.id)!;
    const pts = slots(ZONE_GEOM[z.id], members.length);
    return members.map((cell, i) => ({ key: `${z.id}:${cell.item.id}`, cell, zone: z, x: pts[i][0], y: pts[i][1] }));
  }), [drawnZones, byZone]);

  const [selected, setSelected] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const lastEnter = useRef<{ key: string; t: number } | null>(null);

  const href = (id: string) => `#/${page.id}/${id}`;
  const open = (id: string) => { location.hash = href(id); };
  const sel = selected ? cells.find((c) => c.item.id === selected) ?? null : null;
  const selZones = sel ? layout.zones.filter((z) => sel.item.location && z.match.includes(sel.item.location.trim())) : [];
  const hoverPlaced = hover ? placed.find((p) => p.key === hover) ?? null : null;
  const activeZones = new Set<string>([...selZones.map((z) => z.id), ...(hoverPlaced ? [hoverPlaced.zone.id] : [])]);

  const onKey = (e: KeyboardEvent, key: string, id: string) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    const now = Date.now();
    if (e.key === "Enter" && lastEnter.current?.key === key && now - lastEnter.current.t < 600) {
      lastEnter.current = null;
      open(id);
      return;
    }
    if (e.key === "Enter") lastEnter.current = { key, t: now };
    setSelected(id);
  };

  const toggle = (id: string) => setHidden((h) => {
    const n = new Set(h);
    if (n.has(id)) n.delete(id); else n.add(id);
    return n;
  });

  const pill = (z: TissueZone) => {
    const ps = placed.filter((p) => p.zone.id === z.id);
    const xs = ps.map((p) => p.x), ys = ps.map((p) => p.y);
    const pad = 17;
    const x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + pad, y0 = Math.min(...ys) - pad, y1 = Math.max(...ys) + pad;
    const g = ZONE_GEOM[z.id];
    const active = activeZones.has(z.id);
    return (
      <g key={z.id} className={`tx-zone${active ? " active" : ""}`}>
        {g.points ? ps.map((p) => <circle key={p.key} className="tx-zone-pill" cx={p.x} cy={p.y} r={pad} />)
          : <rect className="tx-zone-pill" x={x0} y={y0} width={x1 - x0} height={y1 - y0} rx={pad} />}
        {g.leader && <line className="tx-leader" x1={g.leader[0]} y1={g.leader[1]} x2={g.leader[2]} y2={g.leader[3]} />}
        <text className="tx-zone-label" x={g.label.x} y={g.label.y} textAnchor={g.label.anchor}
          style={{ fontSize: g.label.size ?? 20 }}>{z.label}</text>
      </g>
    );
  };

  const tip = hoverPlaced && !hidden.has(hoverPlaced.cell.lineage) ? hoverPlaced : null;
  const tipW = tip ? Math.max(60, tip.cell.item.name.length * 8.2 + 22) : 0;
  const tipX = tip ? Math.min(Math.max(tip.x - tipW / 2, 6), VIEW.w - tipW - 6) : 0;
  const tipY = tip ? (tip.y < 70 ? tip.y + 18 : tip.y - 48) : 0;

  const zoneList = [...drawnZones, ...undrawnZones];

  return (
    <div className="tx">
      <div className="tx-legend" role="group" aria-label="Show or hide cell lineages">
        {lineages.map((l) => (
          <button key={l.id} type="button" className={`tx-toggle${hidden.has(l.id) ? " off" : ""}`}
            aria-pressed={!hidden.has(l.id)} onClick={() => toggle(l.id)}>
            <MiniGlyph lineage={l.id} />{l.title}
          </button>
        ))}
      </div>

      <div className="tx-main">
        <div className="tx-figure">
          <div className="tx-scroll">
            <svg className="tx-svg" viewBox={`0 0 ${VIEW.w} ${VIEW.h}`} role="group"
              aria-label="Schematic of healthy lung tissue with cell types placed by their cards' locations"
              onClick={(e) => { if (e.target === e.currentTarget) setSelected(null); }}>
              <Anatomy />
              {drawnZones.map(pill)}
              {placed.map((p) => {
                const isHidden = hidden.has(p.cell.lineage);
                if (isHidden) return null;
                const isSel = p.cell.item.id === selected;
                return (
                  <g key={p.key} className={`tx-cell${isSel ? " selected" : ""}${hover === p.key ? " hover" : ""}`}
                    tabIndex={0} role="button" aria-label={p.cell.item.name} aria-pressed={isSel}
                    onClick={() => setSelected(p.cell.item.id)}
                    onDoubleClick={() => open(p.cell.item.id)}
                    onKeyDown={(e) => onKey(e, p.key, p.cell.item.id)}
                    onMouseEnter={() => setHover(p.key)} onMouseLeave={() => setHover((h) => (h === p.key ? null : h))}
                    onFocus={() => setHover(p.key)} onBlur={() => setHover((h) => (h === p.key ? null : h))}>
                    <circle className="tx-hit" cx={p.x} cy={p.y} r={14} />
                    {isSel && <circle className="tx-ring" cx={p.x} cy={p.y} r={17} />}
                    <Glyph lineage={p.cell.lineage} x={p.x} y={p.y} />
                  </g>
                );
              })}
              {tip && (
                <g className="tx-tip" pointerEvents="none">
                  <rect x={tipX} y={tipY} width={tipW} height={30} rx={7} />
                  <text x={tipX + tipW / 2} y={tipY + 20} textAnchor="middle">{tip.cell.item.name}</text>
                </g>
              )}
            </svg>
          </div>
          <p className="tx-caption">Schematic, not to scale. Each cell is placed only where its card's sources locate it.
            <span className="tx-swipe"> Swipe the diagram sideways to see all of it.</span></p>
        </div>

        <div className="tx-tray">
            <h4>Location not recorded on these cards</h4>
            <div className="tx-tray-cells">
              {unplaced.filter((c) => !hidden.has(c.lineage)).map((c) => (
                <button key={c.item.id} type="button" className={`tx-tray-cell${c.item.id === selected ? " selected" : ""}`}
                  aria-pressed={c.item.id === selected}
                  onClick={() => setSelected(c.item.id)} onDoubleClick={() => open(c.item.id)}>
                  <MiniGlyph lineage={c.lineage} />{c.item.name}
                </button>
              ))}
            </div>
        </div>

        <aside className="tx-panel" aria-live="polite">
          {sel ? (
            <>
              <p className="tx-panel-kicker"><MiniGlyph lineage={sel.lineage} />{sel.lineageTitle}</p>
              <h3>{sel.item.name}</h3>
              <dl>
                <dt>Location on card</dt>
                <dd>{sel.item.location ? <q>{sel.item.location}</q> : <span className="tx-muted">not recorded</span>}</dd>
                {selZones.length > 0 && (<><dt>Drawn in</dt><dd>{selZones.map((z) => z.label).join("; ")}</dd></>)}
                <dt>Markers</dt>
                <dd>{sel.item.markers.length
                  ? <span className="tx-chips">{sel.item.markers.map((m) => <code key={m} className="gene-chip">{m}</code>)}</span>
                  : <span className="tx-muted">none listed</span>}</dd>
              </dl>
              {sel.item.summary && <p className="tx-summary">{firstSentence(sel.item.summary)}</p>}
              <button type="button" className="tx-open" onClick={() => open(sel.item.id)}>Open card</button>
            </>
          ) : (
            <p className="tx-muted">Click a cell to see what it is.</p>
          )}
          <p className="tx-hint">Double-click a cell to open its card.</p>
        </aside>
      </div>

      <details className="tx-list">
        <summary>Cells by location (text list)</summary>
        <ul>
          {zoneList.map((z) => (
            <li key={z.id}><strong>{z.label}</strong>{": "}
              {byZone.get(z.id)!.map((c, i) => (
                <span key={c.item.id}>{i > 0 && ", "}<a href={href(c.item.id)}>{c.item.name}</a></span>
              ))}
            </li>
          ))}
          <li><strong>Location not recorded on these cards</strong>{": "}
            {unplaced.map((c, i) => (
              <span key={c.item.id}>{i > 0 && ", "}<a href={href(c.item.id)}>{c.item.name}</a></span>
            ))}
          </li>
        </ul>
      </details>
    </div>
  );
}
