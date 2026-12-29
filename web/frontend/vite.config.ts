import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vitest/config";
import { loadEnv, type Plugin } from "vite";
import { fileURLToPath } from "node:url";

/**
 * Strip redundant legacy KaTeX `.woff` and `.ttf` fallbacks (~797 KB) while
 * keeping `.woff2` (100% supported by Chromium/Electron/modern browsers) and
 * leaving `lxgw-wenkai` / `noto-serif-sc` / `Luo` `.woff2` fonts untouched.
 */
function stripRedundantKatexFonts(): Plugin {
  const LEGACY_KATEX_SRC = /,?\s*url\([^)]*KaTeX_[^)]*\.(?:woff|ttf)\)\s*format\(["'](?:woff|truetype)["']\)/gi;
  return {
    name: "bobodan-strip-redundant-katex-fonts",
    enforce: "pre",
    transform(code, id) {
      if (!id.replace(/\\/g, "/").includes("/katex/dist/") || !id.endsWith(".css")) {
        return null;
      }
      const next = code.replace(LEGACY_KATEX_SRC, "");
      return next === code ? null : { code: next, map: null };
    },
    generateBundle(_options, bundle) {
      for (const fileName of Object.keys(bundle)) {
        if (/KaTeX_.*\.(?:ttf|woff)$/i.test(fileName)) {
          delete bundle[fileName];
        }
      }
    },
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "");
  return {
    plugins: [stripRedundantKatexFonts(), react(), tailwindcss()],
    resolve: {
      alias: {
        "@": fileURLToPath(new URL("./src", import.meta.url)),
      },
    },
    server: {
      host: "127.0.0.1",
      port: 5173,
      proxy: {
        "/api": env.BOBODAN_API_URL || "http://127.0.0.1:8000",
      },
    },
    test: {
      environment: "jsdom",
      setupFiles: "./src/test/setup.ts",
      exclude: ["e2e/**", "node_modules/**", "dist/**"],
    },
  };
});
