// Hidden (#/hidden, docs/design-panes.md 6.7): everything put out of sight with Hide, grouped by kind, each with Open
// and Unhide. The rows are the ref slice the store keeps (GET /api/refs), so Unhide shows at once and works offline.
import { Eye, EyeOff } from "lucide-react";
import { useMemo } from "react";
import { RowGroup, SectionHeader } from "@/components/Row";
import { Button } from "@/components/ui/button";
import { useStore } from "@/data/store";
import type { RefRow } from "@/data/refstate";
import { ago } from "@/lib/dates";
import { insideLabel, linkable, parseRef, refPath, splitInner } from "@/lib/pane";
import { findView } from "@/data/views";
import { useUI } from "@/ui-state";
import { cn } from "@/lib/utils";
import { ScreenHeader } from "./ScreenHeader";

const GROUPS: { name: string; kinds: string[] }[] = [
  { name: "Tasks and chats", kinds: ["task", "run"] },
  { name: "Tickets", kinds: ["ticket"] },
  { name: "Jobs", kinds: ["job"] },
  { name: "Docs", kinds: ["doc"] },
  { name: "Views", kinds: ["view"] },
  { name: "Sections", kinds: ["section"] },
  { name: "Parts of the detail", kinds: ["part"] },
  { name: "Other", kinds: [] },
];

const groupOf = (r: RefRow) => GROUPS.findIndex((g) => g.kinds.includes(r.ref.slice(0, r.ref.indexOf(":")))) < 0 ? GROUPS.length - 1 : GROUPS.findIndex((g) => g.kinds.includes(r.ref.slice(0, r.ref.indexOf(":"))));

export function Hidden() {
  const ui = useUI();
  const { refStates, setHidden, readOnly, now, task, allViews } = useStore();
  const phone = ui.layout === "phone";
  const rows = useMemo(() => refStates.filter((r) => r.hidden && (r.scope ?? "") === ""), [refStates]);
  const groups = GROUPS.map((g, i) => ({ ...g, rows: rows.filter((r) => groupOf(r) === i).sort((a, b) => (b.updated ?? "").localeCompare(a.updated ?? "")) })).filter((g) => g.rows.length);
  ui.visibleIds.current = [];
  ui.listCtx.current = null;
  // what the store knows (a task's title, a view's name), else the title the server gave, else the id
  const title = (r: RefRow) => {
    const p = parseRef(r.ref);
    const t = p?.kind === "task" ? task(p.id) : undefined;
    if (p?.kind === "section") return insideLabel(p, { view: findView(allViews, splitInner(p.id)[0])?.name });
    if (p?.kind === "part") return insideLabel(p);
    if (p?.kind === "view") { const v = findView(allViews, p.id); if (v) return v.name; }
    return t?.title ?? (r.title && r.title !== p?.id ? r.title : p?.id ?? r.ref);
  };
  return (
    <div className={cn("mx-auto w-full", phone ? "px-(--pad-x)" : "max-w-(--content-max) px-(--pad-x)")}>
      <ScreenHeader oneLine title="Hidden" sub={rows.length ? `${rows.length}` : undefined} find={false} />
      {!rows.length ? (
        <div className="flex flex-col items-center gap-2 px-6 py-16 text-center text-fg-3" data-testid="hidden-empty">
          <EyeOff className="size-6" /><div className="text-[15px]">Nothing is hidden.</div>
          <div className="max-w-[360px] text-[13px]">Hide takes a task, ticket, job or doc out of your lists without changing it, or a section or a part of the detail off the screen. It turns up here.</div>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5 pb-8" data-testid="hidden-list">
          {groups.map((g) => (
            <section key={g.name} data-testid="hidden-group" data-kind={g.name}>
              <SectionHeader title={g.name} count={g.rows.length} />
              <RowGroup>
                {g.rows.map((r) => {
                  const p = parseRef(r.ref);
                  const to = p && linkable(p.kind) ? `#${refPath(p)}` : undefined;   // a part has no address of its own
                  return (
                    <div key={r.ref} data-testid="hidden-row" data-ref={r.ref} className="flex min-h-14 items-center gap-2 px-4 py-2">
                      <div className="min-w-0 flex-1">
                        {to ? <a href={to} data-testid="hidden-open" className="block truncate text-[15px] text-fg hover:underline">{title(r)}</a>
                          : <div data-testid="hidden-open" className="truncate text-[15px] text-fg">{title(r)}</div>}
                        <div className="truncate text-[12.5px] text-fg-3">{r.exists === false ? "No longer there. " : ""}{p?.kind === "part" ? "Left out of every such detail. " : ""}{r.updated ? `Hidden ${ago(r.updated.slice(0, 19), now)}` : "Hidden"}</div>
                      </div>
                      {to && <Button variant="ghost" asChild className="shrink-0 text-fg-2 max-sm:hidden"><a href={to}>Open</a></Button>}
                      <Button variant="ghost" data-write data-testid="unhide" disabled={readOnly} onClick={() => void setHidden(r.ref, false)} className="shrink-0 text-fg-2 hover:text-fg"><Eye />Unhide</Button>
                    </div>
                  );
                })}
              </RowGroup>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
