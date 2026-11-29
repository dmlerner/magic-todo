// "Report a bug" (todo yhtg): from any screen (the "!" key, the palette, the sidebar / rail / Browse), a few
// words become a Pebble ticket in the project they are about (POST /api/pebble/report). The text is a capture:
// it is kept on this device until it is filed, so a failure, a close or a reload never loses it.
// It carries a screenshot of the page it was opened from (MTD-dpj2xj, lib/screenshot.ts), which can be left off.
import { Bug, ImageOff, Lightbulb, Send, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { fileReport, usePebble } from "@/data/pebble";
import { useStore } from "@/data/store";
import { runFor } from "@/data/selectors";
import { relevantProject, reportContext, reportFolder, routeProject, selfProject } from "@/lib/report";
import { currentShot } from "@/lib/screenshot";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { Button } from "./ui/button";
import { Dialog, DialogContent, SheetContent } from "./ui/sheet";

const DRAFT_KEY = "mt2.reportDraft";
type Draft = { text: string; kind: "bug" | "task" };

function loadDraft(): Draft {
  try { const d = JSON.parse(localStorage.getItem(DRAFT_KEY) ?? "null"); if (d && typeof d.text === "string") return { text: d.text, kind: d.kind === "task" ? "task" : "bug" }; } catch { /* none */ }
  return { text: "", kind: "bug" };
}
function saveDraft(d: Draft) {
  try { if (d.text) localStorage.setItem(DRAFT_KEY, JSON.stringify(d)); else localStorage.removeItem(DRAFT_KEY); } catch { /* not kept */ }
}

export function ReportSheet() {
  const ui = useUI();
  const phone = ui.layout === "phone";
  const body = <ReportBody />;
  return (
    <Dialog open={ui.report} onOpenChange={ui.setReport}>
      {phone ? (
        <SheetContent side="bottom" title="Report a bug" className="rounded-t-2xl" noShot>
          <div className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-line-strong" />
          {body}
        </SheetContent>
      ) : (
        <DialogContent title="Report a bug" className="top-[10vh] w-[min(560px,calc(100vw-24px))]" noShot>{body}</DialogContent>
      )}
    </Dialog>
  );
}

function ReportBody() {
  const ui = useUI();
  const { route } = ui;
  const { task, runs, notify, readOnly } = useStore();
  const { view } = usePebble();
  const [draft, setDraft] = useState(loadDraft);
  const [chosen, setChosen] = useState<string | null>(null);   // null: the project the screen is about
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef<HTMLTextAreaElement>(null);

  const projects = useMemo(() => (view?.projects ?? []).filter((p) => !p.hidden), [view]);
  const at = routeProject(route.params);
  const open = route.task ? task(route.task) : null;
  const folder = open ? reportFolder(open, runFor(runs, open.id)) : null;   // a run's cwd first (MTD-dpj2xj)
  // The page screenshot: undefined while it is taken, null when there is none.
  const [shot, setShot] = useState<string | null | undefined>(() => (currentShot() ? undefined : null));
  const [withShot, setWithShot] = useState(true);
  useEffect(() => { let live = true; void currentShot()?.then((s) => { if (live) setShot(s); }); return () => { live = false; }; }, []);
  const auto = relevantProject(projects, { project: at.project, folder });
  const first = selfProject(projects);
  const ordered = useMemo(() => (first ? [first, ...projects.filter((p) => p !== first)] : projects), [projects, first]);
  const project = (chosen ? projects.find((p) => p.key === chosen) : null) ?? auto;
  const projectName = (key: string | null) => projects.find((p) => p.key === key)?.name ?? null;

  const context = reportContext({
    screen: route.screen, url: location.href, ua: navigator.userAgent, build: typeof __BUILD__ === "string" ? __BUILD__ : undefined,
    task: open ? { id: open.id, title: open.title, cwd: folder } : null, ticket: at.ticket, project: projectName(at.project),
  });

  // Again after a beat: opened from a menu, the menu hands focus back to its trigger as it closes and the
  // dialog's focus trap then lands on the first button (seen from the task page's More menu).
  useEffect(() => { ref.current?.focus(); const t = setTimeout(() => ref.current?.focus(), 120); return () => clearTimeout(t); }, []);
  const set = (d: Draft) => { setDraft(d); saveDraft(d); setError(null); };

  const send = async () => {
    if (!draft.text.trim() || busy) return;
    setBusy(true); setError(null);
    try {
      // Still being taken: wait a little for it, never long (the words matter more than the picture).
      const image = !withShot ? null : shot !== undefined ? shot
        : await Promise.race([currentShot() ?? Promise.resolve(null), new Promise<null>((r) => setTimeout(() => r(null), 4000))]);
      const t = await fileReport({
        text: draft.text.trim(), kind: draft.kind, priority: 1, context,
        ...(project ? { project: project.key } : folder ? { folder } : {}),
        ...(image ? { screenshot: image } : {}),
      });
      saveDraft({ text: "", kind: draft.kind });
      setDraft({ text: "", kind: draft.kind });
      setChosen(null);
      ui.setReport(false);
      notify({ title: `Filed ${t.id} in ${projectName(t.project) ?? t.project}`, detail: t.title });
    } catch (e) {
      setError(e instanceof Error ? e.message || "Could not file it" : String(e));
    } finally { setBusy(false); }
  };

  const seg = (on: boolean) => cn("inline-flex h-9 items-center gap-1.5 rounded-md px-3 text-[13.5px] font-medium", on ? "bg-white/[0.1] text-fg" : "text-fg-3 hover:text-fg-2");
  const ctxLine = [context.page];
  return (
    <div className="flex flex-col gap-3 overflow-y-auto px-4 pb-4 pt-3 sm:px-5" data-testid="report-sheet">
      <div className="flex items-center gap-2.5">
        <span className="grid size-8 place-items-center rounded-lg border border-line bg-raised"><Bug className="size-4 text-fg-2" /></span>
        <div className="text-[16px] font-semibold text-fg">Report a bug</div>
        <div className="ml-auto flex rounded-lg bg-well p-0.5" role="radiogroup" aria-label="Kind">
          <button type="button" role="radio" aria-checked={draft.kind === "bug"} className={seg(draft.kind === "bug")} onClick={() => set({ ...draft, kind: "bug" })} data-testid="report-bug"><Bug className="size-3.5" />Bug</button>
          <button type="button" role="radio" aria-checked={draft.kind === "task"} className={seg(draft.kind === "task")} onClick={() => set({ ...draft, kind: "task" })} data-testid="report-idea"><Lightbulb className="size-3.5" />Idea</button>
        </div>
      </div>
      <textarea ref={ref} autoFocus rows={5} value={draft.text} onChange={(e) => set({ ...draft, text: e.target.value })}
        onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void send(); } }}
        placeholder={draft.kind === "bug" ? "What went wrong? The first line is the title." : "What should it do? The first line is the title."}
        data-testid="report-text" className="min-h-[120px] w-full resize-y rounded-lg border border-line bg-well p-3 text-[15px] text-fg outline-none placeholder:text-fg-4 focus:border-line-strong" />
      <div className="flex items-center gap-2 text-[13px] text-fg-3">
        <label htmlFor="report-project" className="shrink-0">Project</label>
        {projects.length ? (
          <select id="report-project" value={project?.key ?? ""} onChange={(e) => setChosen(e.target.value)} data-testid="report-project"
            className="h-9 min-w-0 flex-1 rounded-md border border-line bg-well px-2 text-[14px] text-fg outline-none focus:border-line-strong">
            {ordered.map((p) => <option key={p.key} value={p.key}>{p.name}{p === first ? " (this app)" : ""}</option>)}
          </select>
        ) : <span className="text-fg-4">chosen by the server{folder ? " from the task's folder" : ": magic-todo"}</span>}
      </div>
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1 text-[12px] leading-snug text-fg-4" data-testid="report-context">
          Attached: {ctxLine[0]}{context.folder ? `, ${context.folder}` : ""}{withShot && shot !== null ? ", a screenshot of the page" : ""}
        </div>
        {shot !== null && (
          <button type="button" onClick={() => setWithShot(!withShot)} data-testid="report-shot" aria-pressed={withShot}
            title={withShot ? "Screenshot attached: tap to leave it off" : "Screenshot left off: tap to attach it"}
            className={cn("relative grid h-16 w-12 shrink-0 place-items-center overflow-hidden rounded-md border border-line bg-well", !withShot && "opacity-50")}>
            {shot ? <img src={shot} alt="Screenshot of the page" className="size-full object-cover object-top" /> : <span className="size-4 animate-pulse rounded-full bg-line-strong" />}
            {!withShot && <ImageOff className="absolute size-5 text-fg" />}
          </button>
        )}
      </div>
      {error && <div role="alert" data-testid="report-error" className="flex items-start gap-2 rounded-lg border border-line bg-well p-2.5 text-[13px] text-fg-2"><TriangleAlert className="mt-0.5 size-4 shrink-0 text-late" /><span>{error}. Your text is kept.</span></div>}
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1 text-[12px] text-fg-4">Becomes a P1 ticket in {project?.name ?? "the right project"}&apos;s Pebble.</div>
        <Button variant="primary" onClick={() => void send()} disabled={!draft.text.trim() || busy || readOnly} data-testid="report-send"><Send />{busy ? "Sending…" : "Send"}</Button>
      </div>
    </div>
  );
}
