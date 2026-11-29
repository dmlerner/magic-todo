// KaTeX for Markdown maths (todo rmv6). Its own chunk (assets/math.js), loaded by components/Markdown.tsx
// only when a text has maths in it, so the app's first load doesn't carry it. Its CSS is in app.css
// (cssCodeSplit is off); the browser fetches a KaTeX font only when a formula uses it, and only the
// woff2 files are built (vite.config.ts strips the woff/ttf fallbacks).
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import type { Options } from "react-markdown";

type PluggableList = NonNullable<Options["remarkPlugins"]>;
import "katex/dist/katex.min.css";

export const remarkPlugins: PluggableList = [remarkMath];
// Untrusted text (Claude writes from web pages): trust stays off, so \href, \url and \html* are
// refused; a formula KaTeX can't parse is shown as its source in red instead of breaking the page.
export const rehypePlugins: PluggableList = [[rehypeKatex, { throwOnError: false, strict: "ignore", trust: false, maxExpand: 200, errorColor: "var(--color-late)" }]];
