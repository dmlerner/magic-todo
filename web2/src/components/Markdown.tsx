import { useEffect, useMemo, useState, type MouseEvent, type ReactNode } from "react";
import ReactMarkdown, { defaultUrlTransform, type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowUpRight } from "lucide-react";
import { cn } from "@/lib/utils";
import { attachmentUrl, isOwnImage } from "@/lib/images";
import { mayHaveMath, prepareMath } from "@/lib/math";
import { remarkRefs, ticketIndex, type RefIndex } from "@/lib/refs";
import { href, PANE_PARAM, parseHash } from "@/lib/router";
import { parseRef, refPath } from "@/lib/pane";
import { useStoreMaybe } from "@/data/store";
import { usePebbleMaybe } from "@/data/pebble";
import type { Task } from "@/data/types";
import { CODE_DOC, headingId, remarkHeadingIds, resolveDocLink, type DocRef } from "@/lib/docs";
import { docHref, openDoc, useDocBase } from "./docnav";

// Notes and Claude results are untrusted text (Claude writes them from web pages). They are
// rendered as Markdown only: raw HTML in them is dropped (skipHtml, and no rehype-raw), and
// URLs go through react-markdown's allow-list (http, https, mailto, tel, relative), so a
// `javascript:` link becomes an empty href. Links open in a new tab without an opener.
//
// Images (todo MTD-8jdsqh): only this server's own files are shown, as `![alt](attachment:ID)` (ID from
// `todo attach`, "attached ID ...") or `![alt](/api/artifacts/ID/file)`. Anything else, any remote
// URL included, stays an `[image: alt]` placeholder, so untrusted text can't plant a tracking pixel.
//
// Maths (todo rmv6): `$x$`, `$$x$$`, `\(x\)` and `\[x\]` render with KaTeX (lib/math.ts says which
// dollars count; prices don't). KaTeX is a separate chunk, fetched the first time a text has maths;
// until it arrives (a moment, once) the text shows as written.
//
// Task and ticket ids (todo qx02): "job d0qv", "MTD-akk44u" become in-app links (lib/refs.ts says which
// count). They open the task or ticket in this tab, on the current screen, like tapping it in a list.
//
// Docs (MTD-aztc61): every heading gets an id (lib/docs.ts), and a `#heading` link scrolls to it inside this
// text (the app's own address is the hash, so it must not change). Under a DocBaseContext (components/docnav.ts:
// a ticket, a task with a working folder, a project doc), a relative link to a .md file and `docs/x.md` in code
// open that doc of the project in the app's viewer (MarkdownViewer.tsx).
const safeUrl = (url: string) => attachmentUrl(url) ?? defaultUrlTransform(url);

/** Every single newline a hard line break, outside code fences: Pebble tickets are written as
 *  plain text whose line breaks mean something ("1. Kitchen display\n   a. say ..."). */
export function hardBreaks(md: string): string {
  return md.split(/(^```[\s\S]*?^```|^\$\$\n[\s\S]*?^\$\$$)/m).map((part, i) => (i % 2 ? part : part.replace(/([^\n])\n(?=[^\n])/g, "$1  \n"))).join("");
}

// Module-level on purpose (todo task jhz2): an inline `components={{ table: () => ... }}` is a new
// component type on every render, so React remounts the table on each live update and a table
// scrolled sideways snaps back to its first column.
/** Where a click on a `data-ref` link goes, from the current address: "task:d0qv" or "ticket:<project key>:<id>"
 *  opens beside the screen that is showing. (The link's own address is the permalink, for a new tab or a copy.) */
function refHref(ref: string): string {
  const r = parseHash(location.hash);
  const params = Object.fromEntries(r.params);
  delete params[PANE_PARAM];
  if (ref.startsWith("task:")) return href(r.screen, ref.slice(5), params);
  return href(r.screen, null, { ...params, [PANE_PARAM]: ref.slice(7) });
}

function openRef(e: MouseEvent<HTMLAnchorElement>, ref: string) {
  e.stopPropagation(); // a bubble or row under the text has its own tap
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return; // new tab etc.: the browser's
  e.preventDefault();
  location.hash = refHref(ref);
}

/** `#/i/...` when `href` is one of the app's permalinks (`todo link` prints them, Claude cites them; docs/design-panes.md
 *  5, F9): the bare hash, or a full URL of this app (same origin, or the app's port 8445 on another of its names). */
function permalinkHash(href: string | undefined): string | null {
  if (!href) return null;
  if (href.startsWith("#/i/")) return href;
  try {
    const u = new URL(href);
    return u.hash.startsWith("#/i/") && (u.origin === location.origin || u.port === "8445") ? u.hash : null;
  } catch { return null; }
}

function openPermalink(e: MouseEvent<HTMLAnchorElement>, hash: string) {
  e.stopPropagation();
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  location.hash = hash;   // App's RefRoute replaces it with the item's home
}

/** Scroll to heading `#anchor` inside the doc or text the link is in. */
function toAnchor(e: MouseEvent<HTMLElement>, anchor: string) {
  e.preventDefault();
  e.stopPropagation();
  let id = headingId(anchor);
  try { id = headingId(decodeURIComponent(anchor)); } catch { /* keep it as written */ }
  const root = e.currentTarget.closest("[data-doc-root]") ?? e.currentTarget.closest(".prose-mtd") ?? document;
  root.querySelector(`[id="${CSS.escape(id)}"]`)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

function onDoc(e: MouseEvent<HTMLAnchorElement>, d: DocRef) {
  e.stopPropagation();
  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  openDoc(d);
}

function DocLink({ d, children }: { d: DocRef; children: ReactNode }) {
  return <a href={docHref(d)} data-doc={`${d.project}:${d.path}`} onClick={(e) => onDoc(e, d)}>{children}</a>;
}

function Link({ href, children: c, ...rest }: { href?: string; children?: ReactNode }) {
  const base = useDocBase();
  const ref = (rest as Record<string, unknown>)["data-ref"];
  if (typeof ref === "string") {
    const p = parseRef(ref);
    return <a href={p ? `#${refPath(p)}` : refHref(ref)} data-ref={ref} onClick={(e) => openRef(e, ref)}>{c}</a>;
  }
  const perma = permalinkHash(href);
  if (perma) return <a href={perma} data-permalink onClick={(e) => openPermalink(e, perma)}>{c}</a>;
  if (href?.startsWith("#") && href.length > 1) return <a href={href} onClick={(e) => toAnchor(e, href.slice(1))}>{c}</a>;
  const d = base && href ? resolveDocLink(base, href) : null;
  if (d) return <DocLink d={d}>{c}</DocLink>;
  return <a href={href || undefined} target="_blank" rel="noopener noreferrer">
      {c}<ArrowUpRight className="ml-0.5 inline size-3 align-[-1px] opacity-70" />
    </a>;
}

/** Inline `docs/x.md` under a DocBaseContext opens the doc (a block of code has a newline or a language).
 *  Links resolve from the doc's folder (Markdown's rule); code paths from the project's top. */
function Code({ children: c, className, ...rest }: { children?: ReactNode; className?: string }) {
  const base = useDocBase();
  const text = typeof c === "string" ? c : null;
  // a path in prose is named from the project's top ("docs/plan.md"), unless it says ./ or ../
  const from = base && text && /^\.\.?\//.test(text) ? base : base && { project: base.project, path: "" };
  const d = from && text && !className && !text.includes("\n") && CODE_DOC.test(text) ? resolveDocLink(from, text) : null;
  const props = { ...rest, className } as Record<string, unknown>;
  delete props.node;
  const code = <code {...props}>{c}</code>;
  return d ? <DocLink d={d}>{code}</DocLink> : code;
}

const COMPONENTS: Components = {
  a: Link,
  code: Code,
  img: ({ src, alt }) =>
    isOwnImage(src) ? (
      <a href={src} target="_blank" rel="noopener noreferrer" className="inline-block max-w-full">
        <img src={src} alt={alt ?? ""} loading="lazy" className="my-1 block h-auto max-h-96 max-w-full rounded-md border border-line" />
      </a>
    ) : (
      <span className="text-fg-3">[image{alt ? `: ${alt}` : ""}]</span>
    ),
  table: ({ children: c }) => <div className="table-wrap"><table>{c}</table></div>,
};

type MathPlugins = typeof import("./math-plugins");
let mathPlugins: MathPlugins | null = null;
let mathLoading: Promise<MathPlugins> | null = null;
const loadMath = () => (mathLoading ??= import("./math-plugins").then(
  (m) => (mathPlugins = m),
  (e) => { mathLoading = null; throw e; }, // offline before the chunk was cached: try again next time
));

const GFM = [remarkGfm, remarkHeadingIds];

// One index per store/Pebble snapshot, shared by every Markdown on screen (a chat has dozens).
const taskSets = new WeakMap<Task[], Set<string>>();
const ticketFns = new WeakMap<object, (id: string) => string | null>();
const noTicket = () => null;

/** Which ids exist, for lib/refs: the store's tasks and the Pebble view's tickets. Null outside the providers. */
function useRefIndex(): RefIndex | null {
  const tasks = useStoreMaybe()?.tasks;
  const view = usePebbleMaybe()?.view; // its projects' tickets include the asks
  return useMemo(() => {
    if (!tasks) return null;
    let ids = taskSets.get(tasks);
    if (!ids) taskSets.set(tasks, (ids = new Set(tasks.map((t) => t.id))));
    let ticket = noTicket as (id: string) => string | null;
    if (view) {
      ticket = ticketFns.get(view) ?? ticketIndex(view.projects);
      ticketFns.set(view, ticket);
    }
    const have = ids;
    return { task: (id) => have.has(id), ticket };
  }, [tasks, view]);
}

/** KaTeX's plugins once loaded, starting the load if `needed`; null until then. */
function useMath(needed: boolean): MathPlugins | null {
  const [, loaded] = useState(0);
  useEffect(() => {
    if (needed && !mathPlugins) loadMath().then(() => loaded((n) => n + 1), () => {});
  }, [needed]);
  return needed ? mathPlugins : null;
}

/** GFM (tables, task lists, links) and maths. `breaks`: single newlines are line breaks (hardBreaks). */
export function Markdown({ children, className, breaks }: { children: string; className?: string; breaks?: boolean }) {
  const prepared = mayHaveMath(children) ? prepareMath(children) : { text: children, math: false };
  const math = useMath(prepared.math);
  const text = math ? prepared.text : children;
  const refs = useRefIndex();
  const plugins = useMemo(() => {
    const ps: NonNullable<Parameters<typeof ReactMarkdown>[0]["remarkPlugins"]> = math ? [...GFM, ...math.remarkPlugins] : [...GFM];
    if (refs) ps.push([remarkRefs, refs]);
    return ps;
  }, [math, refs]);
  return (
    <div className={cn("prose-mtd", className)}>
      <ReactMarkdown
        remarkPlugins={plugins}
        rehypePlugins={math?.rehypePlugins}
        skipHtml
        urlTransform={safeUrl}
        components={COMPONENTS}
      >
        {breaks ? hardBreaks(text) : text}
      </ReactMarkdown>
    </div>
  );
}
