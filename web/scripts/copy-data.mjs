// Copy the pipeline's overview export into the site. Fails loudly if it is missing: the
// site never ships with stale or invented content.
import { copyFileSync, existsSync, mkdirSync, readdirSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const src = join(here, "..", "..", "data", "exports", "overview");
const dst = join(here, "..", "public", "data", "overview");
if (!existsSync(join(src, "index.json"))) {
  console.error(`missing ${src}/index.json; run: uv run python -m pipeline.overview export`);
  process.exit(1);
}
mkdirSync(dst, { recursive: true });
const files = readdirSync(src).filter((f) => f.endsWith(".json"));
for (const f of files) copyFileSync(join(src, f), join(dst, f));
console.log(`copied ${files.length} overview files from ${src}`);

// Interactive diagram specs (pipeline/diagrams.py), checked at export.
const dsrc = join(src, "diagrams"), ddst = join(dst, "diagrams");
if (existsSync(dsrc)) {
  rmSync(ddst, { recursive: true, force: true });
  mkdirSync(ddst, { recursive: true });
  for (const f of readdirSync(dsrc).filter((f) => f.endsWith(".json"))) copyFileSync(join(dsrc, f), join(ddst, f));
}

// Diagram layout for the healthy-lung tissue schematic (content, not a pipeline export).
const layout = join(here, "..", "..", "data", "overview", "tissue-layout.json");
if (existsSync(layout)) copyFileSync(layout, join(dst, "tissue-layout.json"));

// Figure web copies (pipeline/figures.py), served at figures/<name>.jpg.
const figSrc = join(here, "..", "..", "data", "exports", "figures");
const figDst = join(here, "..", "public", "figures");
if (existsSync(figSrc)) {
  rmSync(figDst, { recursive: true, force: true });
  mkdirSync(figDst, { recursive: true });
  const figs = readdirSync(figSrc).filter((f) => f.endsWith(".jpg"));
  for (const f of figs) copyFileSync(join(figSrc, f), join(figDst, f));
  console.log(`copied ${figs.length} figure files`);
}
