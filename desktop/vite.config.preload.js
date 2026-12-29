import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

const rootDir = fileURLToPath(new URL(".", import.meta.url));

/**
 * Single-file CommonJS bundle for Electron's sandboxed preload script.
 *
 * When `sandbox: true` and `contextIsolation: true` are enabled on Windows,
 * Electron's preload environment cannot resolve relative `require("./...")`
 * chunks from disk reliably; bundling into `dist/preload.bundle.cjs` keeps
 * everything self-contained with only `electron` kept external.
 */
export default defineConfig({
  build: {
    outDir: resolve(rootDir, "dist"),
    emptyOutDir: false,
    sourcemap: false,
    target: "node20",
    lib: {
      entry: resolve(rootDir, "src/preload.ts"),
      formats: ["cjs"],
      fileName: () => "preload.bundle.cjs",
    },
    rollupOptions: {
      external: ["electron"],
      output: {
        inlineDynamicImports: true,
      },
    },
    minify: "esbuild",
  },
});
