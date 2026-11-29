// Projects (#/projects): a read-only look at every project's backlog, what is running, and how long
// the rest should take. Every project, sortable (lib/projectsort; the choice is kept on this device), and found
// and filtered like every list (MTD-i3hy0d): the header's Sort, Find and Filter; the find line's words and
// `is:running|queued|blocked|open`, `project:` are item terms (lib/items.ts).
// One GET /api/projects?all=1, fetched on mount and every 60 s. Tap a project to open it on its State doc
// (components/ProjectFront.tsx, MTD-r2d57p) with a link to its page; its longest chain, queued jobs, blocked
// tickets, docs and where the State came from are behind Details.
// The projects are drawn as the folder tree they are in (todo 84aj): area > subfolder > project, folding per folder.
import { ChevronDown, ChevronRight, CloudOff } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { folderTree, rowsIn, type FolderNode } from "@/data/foldertree";
import { useTreeFolds } from "@/lib/prefs";
import { RowGroup } from "@/components/Row";
import { FilterBar, FilterEmpty, useFilter, type Quick } from "@/components/FilterBar";
import { ChoiceSortMenu } from "@/components/SortMenu";
import { matchItem, type Item } from "@/lib/items";
import { PROJECT_SORTS, readProjectSort, saveProjectSort, sortProjects, type ProjectSortKey } from "@/lib/projectsort";
import { DetailsFold, ProjectDetails, StateDoc, etaText, jobLine, useProjectState, type ProjectRow } from "@/components/ProjectFront";
import { openProject } from "@/components/Pebble";
import { get } from "@/data/api";
import { usePebbleMaybe } from "@/data/pebble";
import { useStore } from "@/data/store";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { ScreenHeader } from "./ScreenHeader";

/** The row as an item (lib/items.ts), for the find line's terms. `project:` is its folder's name, as on tickets. */
function projectItem(p: ProjectRow): Item {
  const jobs = [...p.running, ...p.queued].map((j) => j.title);
  return { kind: "project", id: p.path, title: p.rel, time: p.last_active ?? "", project: p.rel.split("/").pop() ?? p.rel,
    words: [p.why, ...jobs, ...p.chain.map((c) => `${c.id} ${c.title}`), ...p.waiting.map((w) => `${w.id} ${w.title}`)].join(" "),
    running: p.running.length > 0, queued: p.queued.length > 0, blocked: p.waiting.length > 0, open: p.worked };
}

const QUICK: Quick[] = [
  { label: "Running", raw: "is:running" }, { label: "Queued", raw: "is:queued" },
  { label: "Blocked", raw: "is:blocked" }, { label: "Not worked", raw: "-is:open" },
];

type ProjectsData = { now: string; backlog: { mode: string; cap: number | null; cap_why: string; started_today: number; hold: unknown }; projects: ProjectRow[] };

/** An opened project: its State first, a link to its page, the rest behind Details (MTD-r2d57p). */
function ProjectOpen({ p, project }: { p: ProjectRow; project: string }) {
  const st = useProjectState(project);
  return (
    <>
      <StateDoc project={project} path={p.path} st={st} />
      <div className="flex items-center justify-between gap-3">
        <DetailsFold><ProjectDetails p={p} project={project} s={st.s} /></DetailsFold>
        <button type="button" onClick={() => openProject(project)} data-testid="project-open-page"
          className="shrink-0 self-start rounded-lg px-1 py-1 text-[13px] text-fg-2 hover:text-fg hover:underline pointer-coarse:min-h-11">Open project page</button>
      </div>
    </>
  );
}

function Project({ p, indent = 0 }: { p: ProjectRow; indent?: number }) {
  const ui = useUI();
  const [open, setOpen] = useState(false);
  const key = usePebbleMaybe()?.view?.projects.find((x) => x.path === p.path)?.key; // the docs route's {project}
  const stats = [
    ...(p.tickets_left ? [`${p.tickets_left} ticket${p.tickets_left === 1 ? "" : "s"} left`] : []),
    ...(p.queued.length ? [`${p.queued.length} queued`] : []),
    ...(p.waiting.length ? [`${p.waiting.length} blocked`] : []),
    ...(p.chain.length > 1 ? [`chain of ${p.chain.length}`] : []),
    ...(p.per_day != null ? [`${Math.round(p.per_day * 10) / 10}/day`] : []),
  ].join(", ");
  const link = "text-left text-fg-2 hover:text-fg hover:underline";
  return (
    <div data-testid="project-row" data-project={p.rel} className="py-2 pr-2" style={{ paddingLeft: 16 + indent * 16 }}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex w-full items-start gap-2 text-left pointer-coarse:min-h-[48px]">
        <span className="min-w-0 flex-1">
          <span className="block break-words text-[15px] font-semibold leading-[21px] text-fg">{p.rel}</span>
          <span className={cn("block break-words text-[17px] leading-6", p.worked ? "text-fg" : "text-fg-2")}>{etaText(p)}</span>
          {p.worked && p.eta?.half && (
            <span data-testid="project-half" className="block break-words text-[13.5px] leading-5 text-fg-2">Half done: {p.eta.half.text}</span>
          )}
          <span className="block text-[12.5px] leading-[18px] text-fg-3">{stats}</span>
        </span>
        <ChevronDown className={cn("mt-1 size-4 shrink-0 text-fg-3 transition-transform", open && "rotate-180")} />
      </button>
      {p.running.length > 0 && (
        <ul className="mt-1 space-y-0.5">
          {p.running.map((j) => (
            <li key={j.task} className="text-[13.5px] leading-5">
              <button type="button" onClick={() => ui.open(j.task)} className={link}>{j.title}</button>
              <span className="ml-1.5 text-fg-3">{jobLine(j)}</span>
            </li>
          ))}
        </ul>
      )}
      {open && (
        <div className="mt-2 grid gap-2" data-testid="project-detail">
          {key ? <ProjectOpen p={p} project={key} /> : <DetailsFold><ProjectDetails p={p} project={null} /></DetailsFold>}
        </div>
      )}
    </div>
  );
}

/** What a folder holds, rolled up from every project in it. */
function folderSum(rows: ProjectRow[]): string {
  const run = rows.reduce((s, p) => s + p.running.length, 0), q = rows.reduce((s, p) => s + p.queued.length, 0);
  const left = rows.reduce((s, p) => s + p.tickets_left, 0);
  return [`${rows.length} project${rows.length === 1 ? "" : "s"}`, ...(run ? [`${run} running`] : []), ...(q ? [`${q} queued`] : []),
    ...(left ? [`${left} ticket${left === 1 ? "" : "s"} left`] : [])].join(", ");
}

/** The projects as the folder tree they are in (todo 84aj, data/foldertree.ts): an area folds (remembered on this
 *  device; at first open only where something runs or waits in the queue) and says what it holds; below it subfolders
 *  and projects, nested projects under their parent. `open`: everything open (while a find or filter is on). */
function ProjectTree({ nodes, open }: { nodes: FolderNode<ProjectRow>[]; open: boolean }) {
  const [isOpen, setOpen] = useTreeFolds("projects");
  const busy = (n: FolderNode<ProjectRow>) => rowsIn(n).some((p) => p.running.length > 0 || p.queued.length > 0);
  const shown = (n: FolderNode<ProjectRow>) => open || isOpen(n.id, busy(n));
  const fold = (n: FolderNode<ProjectRow>, on: boolean, cls: string, label: ReactNode) => (
    <button type="button" aria-expanded={on} onClick={() => setOpen(n.id, !on)} data-testid="projects-folder" data-folder={n.id}
      className={cn("flex w-full items-center gap-1.5 text-left pointer-coarse:min-h-11", cls)}>
      <ChevronRight className={cn("size-4 shrink-0 text-fg-3 transition-transform duration-150", on && "rotate-90")} />
      {label}
    </button>
  );
  // the rows below an area: a project row, then what is under it; a folder with no project of its own, a fold line
  const below = (ns: FolderNode<ProjectRow>[], depth: number): ReactNode[] => ns.flatMap((n) => {
    if (n.row) return [<Project key={n.id} p={n.row} indent={depth} />, ...below(n.children, depth + 1)];
    const on = shown(n);
    return [
      <div key={n.id} className="py-1.5 pr-2" style={{ paddingLeft: 12 + depth * 16 }}>
        {fold(n, on, "text-[13.5px] text-fg-2", <><span className="max-w-[60%] shrink-0 truncate font-medium">{n.name}/</span><span className="min-w-0 flex-1 truncate text-right text-[12.5px] text-fg-3">{folderSum(rowsIn(n))}</span></>)}
      </div>,
      ...(on ? below(n.children, depth + 1) : []),
    ];
  });
  return (
    <div className="grid grid-cols-1 gap-2" data-testid="projects-tree">
      {nodes.map((n) => {
        const on = shown(n);
        const rows = n.row ? [<Project key={n.id} p={n.row} />, ...below(n.children, 1)] : below(n.children, 0);
        return (
          <section key={n.id} data-testid="projects-area" data-area={n.id} data-open={on || undefined}>
            {fold(n, on, "h-10 px-1", <><span className="max-w-[60%] shrink-0 truncate text-[15px] font-semibold text-fg">{n.name}</span><span className="min-w-0 flex-1 truncate text-right text-[12.5px] text-fg-3">{folderSum(rowsIn(n))}</span></>)}
            {on && <RowGroup>{rows}</RowGroup>}
          </section>
        );
      })}
    </div>
  );
}

export function Projects() {
  const { conn } = useStore();
  const ui = useUI();
  const phone = ui.layout === "phone";
  const [data, setData] = useState<ProjectsData | null>(null);
  const [failed, setFailed] = useState(false);
  const [sort, setSortKey] = useState<ProjectSortKey>(readProjectSort);
  const choose = (k: ProjectSortKey) => { setSortKey(k); saveProjectSort(k); };
  const f = useFilter();
  const shown = useMemo(() => (data ? sortProjects(data.projects.filter((p) => matchItem(f.terms, projectItem(p), f.today)), sort) : []), [data, f.terms, f.today, sort]);

  useEffect(() => {
    if (conn === "offline" || conn === "login") return;
    let live = true;
    const load = () => get<ProjectsData>("/projects?all=1")
      .then((d) => { if (live) { setData(d); setFailed(false); } })
      .catch(() => { if (live) setFailed(true); });
    void load();
    const t = setInterval(() => void load(), 60_000);
    return () => { live = false; clearInterval(t); };
  }, [conn]);

  const b = data?.backlog;
  return (
    <div className={cn("mx-auto w-full", phone ? "px-(--pad-x)" : "max-w-(--content-max) px-(--pad-x)")}>
      <ScreenHeader oneLine title="Projects" sub={phone ? undefined : "How long the backlog should take"}
        sortMenu={<ChoiceSortMenu options={PROJECT_SORTS} value={sort} onChange={choose} phone={phone} testid="projects-sort" />} />
      <FilterBar f={f} count={shown.length} total={data?.projects.length} noun="projects" quick={QUICK} items quiet className="mb-3"
        onOpen={() => { const first = shown[0]; if (!first) return false; document.querySelector<HTMLButtonElement>(`[data-project="${CSS.escape(first.rel)}"] button`)?.click(); return true; }} />
      {(conn === "offline" || failed) && !data ? (
        <div className="flex flex-col items-center gap-2 px-6 py-16 text-center text-fg-3"><CloudOff className="size-6" /><div className="text-[15px] text-fg-2">Projects needs the server</div></div>
      ) : !data ? (
        <div className="grid grid-cols-1 gap-3" aria-busy="true" aria-label="Loading">{[0, 1, 2].map((i) => <div key={i} className="h-20 animate-pulse bg-well" />)}</div>
      ) : (
        <div className="grid grid-cols-1 gap-3">
          <div className="text-[13px] leading-5 text-fg-3" data-testid="projects-backlog">
            {b && <div className="text-fg-2">Backlog {b.mode}, {b.started_today} started today{b.cap != null ? `, hint ${b.cap}` : ""}</div>}
            <div>ETAs are ranges; waits on Alex or a date are left out.</div>
          </div>
          {!f.terms.length && <div className="text-[13px] text-fg-3" data-testid="projects-count">{data.projects.length} project{data.projects.length === 1 ? "" : "s"}</div>}
          {!data.projects.length ? <div className="px-6 py-16 text-center text-[15px] text-fg-3">No projects.</div>
            : !shown.length ? <FilterEmpty f={f} hidden={data.projects.length} noun="projects" />
            : <ProjectTree nodes={folderTree(shown, (p) => p.rel)} open={f.terms.length > 0} />}
        </div>
      )}
    </div>
  );
}
