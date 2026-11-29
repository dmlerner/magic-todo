// Files (#/files, UI 17b; docs/design-skimmable-output.md 2.3): the `files` view record (filter `kind:file`) listed by the
// item engine (lib/items.ts) and drawn by the row (components/Row.tsx ItemRow). Each row is one deliverable a Claude
// run named with an ARTIFACT line, across tasks and jobs (GET /api/artifacts, `todo files`), newest first: its label,
// the task or job it came from as the second line, when. A tap opens it the way the task's Files list does (the
// in-app reader, a tab, or its Drive page on the phone); the task button opens the task it is filed under, the job button its job. Find is the
// shared line: words (the label, the path, the task or job), /regex/, created:<days>.
import { CloudOff, ExternalLink, FileText, Image as ImageIcon, ListChecks, Mic, Workflow } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { ItemRow, RowGroup } from "@/components/Row";
import { jobPane } from "@/components/Jobs";
import { openTicket } from "@/components/Pebble";
import { FilterBar, useFilter } from "@/components/FilterBar";
import { ArtifactViewer, openKind } from "@/components/ArtifactViewer";
import { get } from "@/data/api";
import { useStore } from "@/data/store";
import type { Artifact } from "@/data/types";
import { ago, dayOf, isoTime } from "@/lib/dates";
import { isMobile } from "@/lib/artifacts";
import { evaluateItems, type Item } from "@/lib/items";
import { cn, plural } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { useView } from "./ViewScreen";
import { ScreenHeader } from "./ScreenHeader";

const PAGE = 200;

type FileRow = Artifact & { job?: string };
type File = Item & { file: FileRow };

const fromWhere = (a: FileRow) => (a.job ? `Job ${a.job}` : a.task_title ?? a.task);
const asItem = (a: FileRow): File => ({
  kind: "file", id: String(a.id), title: a.label, words: `${a.path ?? a.url} ${fromWhere(a)}`, time: isoTime(new Date(a.time)), file: a,
});

function glyph(a: FileRow) {
  if (a.kind === "url") return <ExternalLink />;
  if (a.mime?.startsWith("image/")) return <ImageIcon />;
  if (a.mime?.startsWith("audio/")) return <Mic />;
  return <FileText />;
}

function FileItem({ f, now, onRead }: { f: File; now: string; onRead: (a: Artifact) => void }) {
  const ui = useUI();
  const { task } = useStore();
  const a = f.file;
  const how = openKind(a, isMobile(navigator.userAgent));
  const href = how === "drive" ? a.drive ?? a.url : a.url;
  const t = a.job ? undefined : task(a.task);
  const open = () => {
    if (a.missing) return;
    if (how === "read") onRead(a);
    else window.open(href, "_blank", "noopener");
  };
  const name = a.kind === "url" ? (a.path ?? a.url.replace(/^https?:\/\//, "")) : a.path?.replace(/^.*\//, "");
  return (
    <ItemRow kind="file" id={String(a.id)} testid="file-row" data={{ open: how, missing: a.missing }}
      glyph={<span className={cn("text-fg-3", a.missing && "opacity-50")}>{glyph(a)}</span>}
      title={<span className={a.missing ? "text-fg-3 line-through" : undefined}>{a.label}</span>}
      second={<>
        <span className="inline-flex min-w-0 items-center gap-1 truncate">{a.job && <Workflow className="size-3.5 shrink-0" />}<span className="truncate" data-testid="file-from">{fromWhere(a)}</span></span>
        {a.missing ? <span className="shrink-0">file is gone</span> : name && name !== a.label && <span className="truncate font-mono text-[11.5px] max-sm:hidden">{name}</span>}
      </>}
      when={ago(f.time, now)} dim={a.missing}
      onOpen={a.missing ? undefined : open}
      buttons={t ? (
        <button type="button" onClick={() => ui.open(t.id)} aria-label={`Open the task: ${t.title}`} title="Open the task" data-testid="file-task"
          className="grid size-10 shrink-0 place-items-center rounded-xl text-fg-3 hover:bg-white/[0.06] hover:text-fg">
          <ListChecks className="size-4" />
        </button>
      ) : a.job ? (
        <button type="button" onClick={() => openTicket(ui.route.screen, ui.route.params, jobPane(a.job!))} aria-label={`Open the job: ${a.job}`} title="Open the job" data-testid="file-job"
          className="grid size-10 shrink-0 place-items-center rounded-xl text-fg-3 hover:bg-white/[0.06] hover:text-fg">
          <Workflow className="size-4" />
        </button>
      ) : undefined} />
  );
}

export function Files() {
  const { version, conn, now: storeNow } = useStore();
  let now = storeNow;
  const ui = useUI();
  const phone = ui.layout === "phone";
  const view = useView("files");
  const f = useFilter();
  const [limit, setLimit] = useState(PAGE);
  const [data, setData] = useState<{ files: FileRow[]; more: boolean } | null>(null);
  const [failed, setFailed] = useState(false);
  const [reading, setReading] = useState<Artifact | null>(null);

  useEffect(() => {
    if (conn === "offline" || conn === "login") return;
    let live = true;
    get<{ files: FileRow[]; more: boolean }>(`/artifacts?limit=${limit}`)
      .then((d) => { if (live) { setData(d); setFailed(false); } })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [version, limit, conn]);

  const items = useMemo(() => (data?.files ?? []).map(asItem), [data]);
  const newest = items[0]?.time;
  if (newest && newest > now) now = newest;   // never put a file in the future (skewed clocks)
  const rec = view ?? { slug: "files", name: "Files", query: "kind:file", group: "", sections: [] };
  const r = useMemo(() => evaluateItems(rec, items, { typed: f.terms, today: dayOf(now) }), [rec, items, f.terms, now]);   // eslint-disable-line react-hooks/exhaustive-deps
  // No task rows here: the line's arrows and Enter have nothing to step through.
  ui.visibleIds.current = [];
  ui.listCtx.current = null;

  return (
    <div className={cn("mx-auto w-full", phone ? "px-(--pad-x)" : "max-w-(--content-max) px-(--pad-x)")}>
      <ScreenHeader oneLine title={rec.name || "Files"} sub={data ? plural(r.total, "file") : undefined} />
      <FilterBar f={f} count={r.total} total={items.length} noun="files" fixed quiet className="mb-3" />
      {(conn === "offline" || failed) && !data ? (
        <div className="flex flex-col items-center gap-2 px-6 py-16 text-center text-fg-3"><CloudOff className="size-6" /><div className="text-[15px] text-fg-2">Files needs the server</div><div className="text-[13px]">It will list what Claude made once you are back online.</div></div>
      ) : !data ? (
        <div className="grid grid-cols-1 gap-3" aria-busy="true" aria-label="Loading">{[0, 1, 2].map((i) => <div key={i} className="h-14 animate-pulse bg-well" />)}</div>
      ) : !r.total ? (
        <div className="px-6 py-16 text-center text-[15px] text-fg-3" data-testid="files-empty">
          {items.length ? "No file matches." : "Nothing yet. What Claude makes for you (reports, documents, pages) is listed here."}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5" data-testid="files">
          {r.sections.map((s) => (
            <RowGroup key={s.name}>{s.shown.map((x) => <FileItem key={x.id} f={x} now={now} onRead={setReading} />)}</RowGroup>
          ))}
          {data.more && (
            <button type="button" onClick={() => setLimit((n) => n + PAGE)} className="h-12 rounded-xl text-[14px] text-fg-3 hover:text-fg">Show older</button>
          )}
        </div>
      )}
      <ArtifactViewer artifact={reading} onClose={() => setReading(null)} />
    </div>
  );
}
