// The one Markdown viewer (MTD-aztc61, docs/design-declutter.md section 6), the same on phone, tablet and
// desktop. Markdown.tsx renders (GFM tables, task lists, code, maths, ids as links, heading ids, links
// between docs); this file is the viewer around it:
//   MarkdownViewer  inline text (a note, a ticket's description, a result) in its project's DocBase, with
//                   Open full once it is long
//   DocSheet        the full view: title and path, a Rendered / Raw toggle, an outline once the doc is long
//                   (a side column on a wide screen, a Contents fold on the phone), its own actions
//   DocRoute        ?doc=<project key>:<path>[#anchor] on any screen opens that file of the project over it
//                   (GET /api/pebble/{project}/doc); links between docs push the next one, so Back walks back
//   DocList         a project's docs (GET /api/pebble/{project}/docs), each opening in DocRoute
// ArtifactViewer (.md deliverables and attachments) shows its text through DocBody.
import { PaneMenu } from "@/components/PaneMenu";
import { ChevronDown, Code2, FileText, Maximize2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useTabTitle } from "@/lib/use-tab-title";
import { ITEM } from "@/lib/tabtitle";
import { get } from "@/data/api";
import { usePebbleMaybe } from "@/data/pebble";
import { DOC_PARAM, isLong, outline, parseDocValue, projectOf, wantsOutline, type DocBase, type OutlineItem } from "@/lib/docs";
import { go, setParam, useRoute } from "@/lib/router";
import { useStore } from "@/data/store";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { Dialog, SheetClose, SheetContent } from "@/components/ui/sheet";
import { Markdown } from "./Markdown";
import { DocBaseContext, openDoc, useDocBase } from "./docnav";

export { openDoc } from "./docnav";

/** The project a file or folder (absolute path) is in, from the Pebble view; null outside every project. */
export function useProjectBase(path: string | null | undefined, folder = false): DocBase | null {
  const projects = usePebbleMaybe()?.view?.projects;
  return useMemo(() => (projects ? projectOf(projects, path, folder) : null), [projects, path, folder]);
}

/** Markdown below `base` resolves its doc links there (null: leave the surrounding one). */
export function InDoc({ base, children }: { base: DocBase | null | undefined; children: ReactNode }) {
  return base ? <DocBaseContext.Provider value={base}>{children}</DocBaseContext.Provider> : <>{children}</>;
}

const quiet = "inline-flex h-8 items-center gap-1 rounded-md px-1.5 text-[13px] text-fg-3 hover:bg-white/[0.06] hover:text-fg pointer-coarse:h-10";
const iconBtn = "grid size-10 place-items-center rounded-md text-fg-3 hover:bg-white/[0.06] hover:text-fg aria-pressed:bg-white/[0.08] aria-pressed:text-fg";

/** The Open full button (a long result has it beside Copy). */
export function OpenFull({ onClick, className }: { onClick: () => void; className?: string }) {
  return <button type="button" onClick={onClick} data-testid="open-full" className={cn(quiet, className)}><Maximize2 className="size-3.5" />Open full</button>;
}

/** Inline rendered Markdown in its project's DocBase; a long one gets Open full (the DocSheet). */
export function MarkdownViewer({ children: text, title, base, className, breaks, full = true }: {
  children: string; title?: string; base?: DocBase | null; className?: string; breaks?: boolean;
  /** offer Open full when the text is long (default) */ full?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const outer = useDocBase();
  const b = base ?? outer;
  return (
    <InDoc base={base}>
      <div data-doc-root="" data-testid="md-viewer">
        <Markdown breaks={breaks} className={className}>{text}</Markdown>
        {full && isLong(text) && <div className="mt-1 flex justify-end"><OpenFull onClick={() => setOpen(true)} /></div>}
      </div>
      {full && <DocSheet open={open} onClose={() => setOpen(false)} title={title ?? "Text"} text={text} base={b} breaks={breaks} />}
    </InDoc>
  );
}

function Outline({ items, onPick, className }: { items: OutlineItem[]; onPick: (id: string) => void; className?: string }) {
  const top = Math.min(...items.map((i) => i.depth));
  return (
    <nav aria-label="Outline" data-testid="doc-outline" className={cn("text-[13px] leading-[19px]", className)}>
      {items.map((it, i) => (
        <button key={i} type="button" onClick={() => onPick(it.id)} style={{ paddingLeft: `${(it.depth - top) * 12 + 6}px` }}
          className={cn("block w-full truncate rounded px-1.5 py-1 text-left hover:bg-white/[0.06] hover:text-fg pointer-coarse:py-2", it.depth === top ? "text-fg-2" : "text-fg-3")}
          title={it.text}>{it.text}</button>
      ))}
    </nav>
  );
}

/** A doc's body: rendered or raw, with an outline once it is long. Scrolls to `anchor` when given. */
export function DocBody({ text, raw, base, breaks, anchor, wide }: {
  text: string; raw: boolean; base?: DocBase | null; breaks?: boolean; anchor?: string; wide: boolean;
}) {
  const root = useRef<HTMLDivElement>(null);
  const items = useMemo(() => outline(text), [text]);
  const show = !raw && wantsOutline(text, items);
  const [contents, setContents] = useState(false);
  const pick = (id: string) => {
    root.current?.querySelector(`[id="${CSS.escape(id)}"]`)?.scrollIntoView({ behavior: "smooth", block: "start" });
    setContents(false);
  };
  useEffect(() => {
    if (anchor && !raw) requestAnimationFrame(() => root.current?.querySelector(`[id="${CSS.escape(`h-${anchor}`)}"]`)?.scrollIntoView({ block: "start" }));
  }, [anchor, text, raw]);
  const body = raw
    ? <pre data-testid="doc-raw" className="whitespace-pre-wrap break-words font-mono text-[12.5px] leading-[19px] text-fg-2">{text}</pre>
    : <InDoc base={base}><Markdown breaks={breaks} className="text-[15px] leading-[23px] [&_:is(h1,h2,h3,h4)]:scroll-mt-3">{text}</Markdown></InDoc>;
  if (!show) return <div ref={root} data-doc-root="">{body}</div>;
  if (wide) {
    return (
      <div ref={root} data-doc-root="" className="grid grid-cols-[200px_minmax(0,1fr)] gap-5">
        <Outline items={items} onPick={pick} className="sticky top-0 max-h-[calc(100vh-120px)] self-start overflow-y-auto border-r border-line pr-2" />
        {body}
      </div>
    );
  }
  return (
    <div ref={root} data-doc-root="">
      <div className="mb-3 rounded-lg border border-line">
        <button type="button" aria-expanded={contents} onClick={() => setContents(!contents)} data-testid="doc-contents"
          className="flex w-full items-center gap-2 px-3 py-2 text-left text-[13.5px] text-fg-2 pointer-coarse:min-h-11">
          <span className="flex-1">Contents</span><span className="text-fg-4 tnum">{items.length}</span>
          <ChevronDown className={cn("size-4 text-fg-3 transition-transform", contents && "rotate-180")} />
        </button>
        {contents && <Outline items={items} onPick={pick} className="border-t border-line px-1.5 py-1" />}
      </div>
      {body}
    </div>
  );
}

/** The full view of a text or file: header (title, path, Raw, the caller's actions, close), then DocBody. */
export function DocSheet({ open, onClose, title, sub, text, error, base, breaks, anchor, actions, testid = "doc-sheet", markdown = true, children }: {
  open: boolean; onClose: () => void; title: string; sub?: string; text: string | null; error?: string | null;
  base?: DocBase | null; breaks?: boolean; anchor?: string; actions?: ReactNode; testid?: string;
  /** false: plain text, always shown as written (no toggle) */ markdown?: boolean;
  /** shown instead of the text (a picture, a video) */ children?: ReactNode;
}) {
  const ui = useUI();
  const phone = ui.layout === "phone";
  const [rawPick, setRaw] = useState(false);
  const raw = rawPick || !markdown;
  const wide = !phone && markdown && !!text && wantsOutline(text);
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      {open && (
        <SheetContent side="right" title={title} className={cn(phone || ui.solo ? "w-full max-w-none border-l-0" : wide && "w-[min(980px,94vw)]")}>
          <div data-testid={testid} data-raw={raw ? "" : undefined} className="flex h-full min-h-0 flex-col">
            <div className="flex shrink-0 items-start gap-2 border-b border-line px-4 pb-3 pt-[max(12px,env(safe-area-inset-top))]">
              <FileText className="mt-1 size-[18px] shrink-0 text-fg-3" />
              <div className="min-w-0 flex-1">
                <div className="break-words text-[15.5px] font-medium leading-[22px] text-fg">{title}</div>
                {sub && <div className="truncate font-mono text-[11.5px] text-fg-3" title={sub}>{sub}</div>}
              </div>
              {text !== null && markdown && !children && (
                <button type="button" aria-pressed={raw} onClick={() => setRaw(!raw)} aria-label={raw ? "Show rendered" : "Show raw Markdown"}
                  title={raw ? "Show rendered" : "Show raw Markdown"} data-testid="doc-raw-toggle" className={iconBtn}><Code2 className="size-[18px]" /></button>
              )}
              {actions}
              <SheetClose />
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-[max(24px,env(safe-area-inset-bottom))] pt-4">
              {children ?? (error ? <p className="text-[14px] text-fg-2">{error}</p>
                : text === null ? <p className="text-[14px] text-fg-3 shimmer-text">Reading…</p>
                : <DocBody text={text} raw={raw} base={base} breaks={breaks} anchor={anchor} wide={wide} />)}
            </div>
          </div>
        </SheetContent>
      )}
    </Dialog>
  );
}

type Doc = { project: string; folder: string; path: string; title: string | null; text: string; size: number; mtime: string };

const failText = (e: unknown) => {
  const m = e instanceof Error ? e.message : "";
  return m && m !== "Failed to fetch" ? m : "Can't reach the server to read it.";
};

/** ?doc=<project key>:<path> on any screen: that doc of the project, over the screen. Mounted once (App). */
export function DocRoute() {
  const r = useRoute();
  const ref = parseDocValue(r.params.get(DOC_PARAM));
  const key = ref ? `${ref.project}:${ref.path}` : null;
  const [doc, setDoc] = useState<Doc | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!ref) return;
    let live = true;
    setDoc(null);
    setError(null);
    get<Doc>(`/pebble/${encodeURIComponent(ref.project)}/doc?path=${encodeURIComponent(ref.path)}`)
      .then((d) => live && setDoc(d), (e: unknown) => live && setError(failText(e)));
    return () => { live = false; };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  useTabTitle(ref ? doc?.title ?? ref.path.split("/").pop() ?? ref.path : null, ITEM);
  if (!ref) return null;
  return (
    <DocSheet open onClose={() => setParam(DOC_PARAM, null)} testid="doc-route"
      title={doc?.title ?? ref.path.split("/").pop() ?? ref.path} sub={`${ref.project}/${ref.path}`}
      text={doc ? doc.text : null} error={error} base={{ project: ref.project, path: ref.path }} anchor={ref.anchor}
      actions={<PaneMenu refv={{ kind: "doc", id: key! }} onHidden={() => setParam(DOC_PARAM, null)} />} />
  );
}

type DocEntry = { path: string; title: string | null; size: number; mtime: string };

/** A project's docs (README and the rest at the top, then docs/), each opening in the viewer. A doc put away with Hide
 *  (its pane menu, F12) is left out; a quiet "N hidden" line at the foot opens Hidden. */
export function DocList({ project, className }: { project: string; className?: string }) {
  const { isHiddenRef } = useStore();
  const [all, setDocs] = useState<DocEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    get<{ docs: DocEntry[] }>(`/pebble/${encodeURIComponent(project)}/docs`)
      .then((v) => live && setDocs(v.docs), (e: unknown) => live && setError(failText(e)));
    return () => { live = false; };
  }, [project]);
  const docs = all?.filter((d) => !isHiddenRef(`doc:${project}:${d.path}`)) ?? null;
  const hidden = (all?.length ?? 0) - (docs?.length ?? 0);
  const foot = hidden > 0 && (
    <button type="button" onClick={() => go("hidden", null)} data-testid="doc-list-hidden"
      className="mt-1 text-left text-[12.5px] text-fg-4 hover:text-fg-2 hover:underline">{hidden} hidden</button>
  );
  if (error) return <div className={cn("text-fg-3", className)}>{error}</div>;
  if (!docs) return <div className={cn("text-fg-3 shimmer-text", className)}>Reading…</div>;
  if (!docs.length) return <div className={cn("text-fg-3", className)}>{hidden ? <>No docs on show. {foot}</> : "No Markdown docs."}</div>;
  return (
    <ul className={className} data-testid="doc-list">
      {docs.map((d) => (
        <li key={d.path}>
          <button type="button" onClick={() => openDoc({ project, path: d.path })} data-doc={`${project}:${d.path}`}
            className="flex w-full min-w-0 items-baseline gap-2 py-0.5 text-left hover:underline pointer-coarse:min-h-9">
            <span className="min-w-0 truncate text-fg-2">{d.title ?? d.path}</span>
            <span className="ml-auto shrink-0 truncate font-mono text-[11.5px] text-fg-4">{d.path}</span>
          </button>
        </li>
      ))}
      {foot && <li>{foot}</li>}
    </ul>
  );
}
