// The one Markdown viewer's pure parts (MTD-aztc61, docs/design-declutter.md section 6): links between a
// project's docs, heading ids and the outline, when a text counts as long, and the `doc` address param.
// Pure (no React, no DOM), so node's test runner can load it: web2/tests/docs.test.ts.

/** Where a text lives, so its relative links resolve: a Pebble project key and the file's path in it
 *  ("" for text that is about the project but is no file: a ticket, a task's result). */
export type DocBase = { project: string; path: string };
/** One doc of a project, maybe at a heading. */
export type DocRef = { project: string; path: string; anchor?: string };

const MD = /\.(md|markdown)$/i;

/** `a/b/../c.md` -> `a/c.md`; null when it climbs out of the folder. */
export function normalize(path: string): string | null {
  const out: string[] = [];
  for (const part of path.split("/")) {
    if (part === "" || part === ".") continue;
    if (part === "..") { if (!out.length) return null; out.pop(); continue; }
    out.push(part);
  }
  return out.join("/");
}

/** A link in a doc at `base` to another .md of the same project (`plan.md`, `../README.md#rules`,
 *  `/docs/x.md` from the folder's top), or null: a URL with a scheme, `#anchor` only, not Markdown,
 *  or a path that leaves the folder. */
export function resolveDocLink(base: DocBase, link: string): DocRef | null {
  if (!link || /^[a-z][a-z0-9+.-]*:/i.test(link) || link.startsWith("//") || link.startsWith("#")) return null;
  const [rawPath, anchor] = link.split("#", 2);
  let path: string;
  try { path = decodeURIComponent(rawPath.split("?")[0]); } catch { return null; }
  if (!MD.test(path)) return null;
  // the file's folder; a base path ending "/" is a folder itself (a task's working folder)
  const dir = base.path.includes("/") ? base.path.slice(0, base.path.lastIndexOf("/")) : "";
  const joined = path.startsWith("/") ? path : (dir ? `${dir}/${path}` : path);
  const norm = normalize(joined);
  if (!norm) return null;
  return anchor ? { project: base.project, path: norm, anchor } : { project: base.project, path: norm };
}

/** Text in `code` that is a project file path worth a link: `docs/plan.md`, `README.md` (no spaces). */
export const CODE_DOC = /^(?:\.{0,2}\/)?[\w@~+-][\w./@~+-]*\.(?:md|markdown)(?:#[\w-]+)?$/i;

/** GitHub's heading slug: lower case, punctuation dropped, spaces to dashes. */
export function slug(text: string): string {
  return text.trim().toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, "").replace(/\s/g, "-");
}

/** Slugs for headings in order, with GitHub's -1, -2 for repeats. */
export function slugger(): (text: string) => string {
  const seen = new Map<string, number>();
  return (text) => {
    const s = slug(text) || "section";
    const n = seen.get(s) ?? 0;
    seen.set(s, n + 1);
    return n ? `${s}-${n}` : s;
  };
}

/** The element id a heading gets (prefixed, so a doc's "#top" can't collide with the app's own ids). */
export const headingId = (s: string) => `h-${s}`;

export type OutlineItem = { depth: number; text: string; id: string };

/** Inline Markdown in a heading, as plain text (`**a** [b](c)` -> `a b`). */
const plain = (s: string) => s.replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/[*_`~]/g, "").replace(/\s+#+\s*$/, "").trim();

/** The ATX headings (`#` to `###`) outside code fences, in order, with the ids headingIds gives them. */
export function outline(md: string, maxDepth = 3): OutlineItem[] {
  const out: OutlineItem[] = [];
  const next = slugger();
  let fence: string | null = null;
  for (const line of md.split("\n")) {
    const f = line.match(/^\s{0,3}(```|~~~)/);
    if (f) { fence = fence ? (f[1] === fence ? null : fence) : f[1]; continue; }
    if (fence) continue;
    const m = line.match(/^\s{0,3}(#{1,6})\s+(.*)$/);
    if (!m) continue;
    const text = plain(m[2]);
    const id = headingId(next(text)); // every heading takes a slug, shown or not, so ids match the render
    if (m[1].length <= maxDepth && text) out.push({ depth: m[1].length, text, id });
  }
  return out;
}

/** A doc long enough for an outline: 3+ headings and about two screens of text. */
export const wantsOutline = (md: string, items = outline(md)) => items.length >= 3 && md.length > 2500;

/** A text long enough that an inline view offers Open full. */
export const isLong = (md: string) => md.length > 1500 || md.split("\n").length > 30;

type Node = { type: string; value?: string; depth?: number; children?: Node[]; data?: { hProperties?: Record<string, unknown> } };

const nodeText = (n: Node): string => (n.value ?? "") + (n.children ?? []).map(nodeText).join("");

/** remark plugin: every heading gets id="h-<slug>", the same ids `outline` computes from the raw text. */
export function remarkHeadingIds() {
  return (tree: Node) => {
    const next = slugger();
    const walk = (n: Node) => {
      if (n.type === "heading") {
        n.data ??= {};
        n.data.hProperties = { ...n.data.hProperties, id: headingId(next(plain(nodeText(n)))) };
        return;
      }
      n.children?.forEach(walk);
    };
    walk(tree);
  };
}

// --- the address: ?doc=<project key>:<path>[#anchor] on any screen opens the doc over it ---------------

export const DOC_PARAM = "doc";

export function docValue(d: DocRef): string {
  return `${d.project}:${d.path}${d.anchor ? `#${d.anchor}` : ""}`;
}

export function parseDocValue(v: string | null): DocRef | null {
  if (!v) return null;
  const i = v.indexOf(":");
  if (i <= 0) return null;
  const [path, anchor] = v.slice(i + 1).split("#", 2);
  const norm = normalize(path);
  if (!norm || !MD.test(norm)) return null;
  return anchor ? { project: v.slice(0, i), path: norm, anchor } : { project: v.slice(0, i), path: norm };
}

/** The project a file (or with `folder`, a folder) is in: the longest project folder that holds it.
 *  A folder's path ends "/", so links in text about it resolve inside it. */
export function projectOf(projects: { key: string; path: string }[], file: string | null | undefined, folder = false): DocBase | null {
  const b = projectOfFile(projects, file);
  return b && folder && b.path ? { ...b, path: b.path.replace(/\/*$/, "/") } : b;
}

function projectOfFile(projects: { key: string; path: string }[], file: string | null | undefined): DocBase | null {
  if (!file) return null;
  let best: { key: string; path: string } | null = null;
  for (const p of projects) {
    const root = p.path.replace(/\/+$/, "");
    if ((file === root || file.startsWith(root + "/")) && (!best || root.length > best.path.length)) best = { key: p.key, path: root };
  }
  return best ? { project: best.key, path: file.length > best.path.length ? file.slice(best.path.length + 1) : "" } : null;
}
