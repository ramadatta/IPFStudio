// Copy the pipeline's overview export into the site. Fails loudly if it is missing: the
// site never ships with stale or invented content.
import { copyFileSync, existsSync, mkdirSync, readdirSync } from "node:fs";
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
