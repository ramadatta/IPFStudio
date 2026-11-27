import { defineConfig } from "vite";

// Static output: no backend. The pipeline's export is copied into public/data by `npm run data`.
export default defineConfig({ base: "./" });
