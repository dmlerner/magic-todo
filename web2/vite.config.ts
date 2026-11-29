import { createHash } from "node:crypto";
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// WEB2_OUT is set by web2/run so the build lands in web2/dist (in the repo, committed: the
// server serves it and never needs node) while node_modules stays in
// ~/.local/share/magic-todo/web2-build.

const ROOT = import.meta.dirname;

/** Everything the build is made from. tests/test_web.py hashes the same files the same way to
 *  check that the committed dist/ was built from the committed sources. */
export const SOURCE_ROOTS = ["src", "public", "index.html", "package.json", "package-lock.json", "vite.config.ts", "tsconfig.json", "sw.template.js"];
const SKIP = /(^|\/)(\.~[^/]*|[^/]*\.insyncdl|__pycache__|\.DS_Store)$/;

function sourceFiles(): string[] {
  const out: string[] = [];
  const walk = (rel: string) => {
    if (SKIP.test(rel)) return;
    const abs = path.join(ROOT, rel);
    if (statSync(abs).isDirectory()) readdirSync(abs).forEach((n) => walk(`${rel}/${n}`));
    else out.push(rel);
  };
  SOURCE_ROOTS.forEach(walk);
  return out.sort();
}

function sourceHash(): string {
  const h = createHash("sha256");
  for (const rel of sourceFiles()) {
    h.update(rel + "\0");
    h.update(readFileSync(path.join(ROOT, rel)));
    h.update("\0");
  }
  return h.digest("hex");
}

const SOURCES = sourceHash();
const BUILD = SOURCES.slice(0, 12);

function publicFiles(): string[] {
  const out: string[] = [];
  const walk = (rel: string) => {
    const abs = path.join(ROOT, "public", rel);
    if (statSync(abs).isDirectory()) readdirSync(abs).forEach((n) => walk(rel ? `${rel}/${n}` : n));
    else if (!SKIP.test(rel)) out.push(rel);
  };
  walk("");
  return out;
}

/** dist/sw.js (from sw.template.js, with this build's file list) and dist/build.json. */
function shell(): Plugin {
  return {
    name: "mtd-shell",
    apply: "build",
    // Last (order "post"): with cssCodeSplit off, Vite adds app.css in its own generateBundle, and
    // a list taken before that leaves the stylesheet out of the offline cache.
    generateBundle: { order: "post", handler(_, bundle) {
      const files = ["/", ...Object.keys(bundle), ...publicFiles()]
        .filter((f) => !f.endsWith(".map") && f !== "index.html")
        .map((f) => (f.startsWith("/") ? f : "/" + f));
      const sw = readFileSync(path.join(ROOT, "sw.template.js"), "utf8")
        .replace("__BUILD__", JSON.stringify(BUILD))
        .replace("__SHELL__", JSON.stringify([...new Set(files)].sort(), null, 2));
      this.emitFile({ type: "asset", fileName: "sw.js", source: sw });
      this.emitFile({ type: "asset", fileName: "build.json", source: JSON.stringify({ build: BUILD, sources: SOURCES }, null, 2) + "\n" });
    } },
  };
}

/** KaTeX's CSS lists each font three times (woff2, woff, ttf); every browser the app runs on reads
 *  woff2, so the other two are dropped and never built into dist/ (todo rmv6). */
function katexWoff2Only(): Plugin {
  return {
    name: "mtd-katex-woff2",
    enforce: "pre",
    transform(code, id) {
      if (!/katex(\.min)?\.css$/.test(id.split("?")[0])) return null;
      return code.replace(/,\s*url\([^)]*\.(woff|ttf)\)\s*format\("(woff|truetype)"\)/g, "");
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), katexWoff2Only(), shell()],
  resolve: { alias: { "@": path.resolve(ROOT, "src") } },
  define: { __BUILD__: JSON.stringify(BUILD) },
  // Always served at / (the PWA's id, start_url and scope are "/").
  base: "/",
  server: {
    // web2/run dev: the API comes from the real server on this machine.
    proxy: { "/api": "http://127.0.0.1:8377", "/login": "http://127.0.0.1:8377" },
  },
  build: {
    outDir: process.env.WEB2_OUT || "dist",
    emptyOutDir: true,
    chunkSizeWarningLimit: 900,
    // One stylesheet (app.css), KaTeX's included, though its JS is a lazy chunk (components/math-plugins.ts).
    cssCodeSplit: false,
    rollupOptions: {
      output: {
        // Stable names, so a rebuild changes files rather than adding new ones to the repo.
        // Freshness comes from the server's no-cache + ETag and the per-build worker cache.
        entryFileNames: "assets/app.js",
        chunkFileNames: "assets/[name].js",
        assetFileNames: (a) => (a.names?.[0] ?? a.name ?? "").endsWith(".css") ? "assets/app.css" : "assets/[name]-[hash][extname]",
      },
    },
  },
});
