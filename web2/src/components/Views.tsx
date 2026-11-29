import { Bookmark, Check } from "lucide-react";
import { useState } from "react";
import { useStore } from "@/data/store";
import { findView, sameQuery, viewHref, viewRefId } from "@/data/views";
import { href, setParam } from "@/lib/router";
import { sortToString } from "@/lib/sort";
import { useSort } from "@/lib/use-sort";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { Chip, type Filter } from "./FilterBar";

/** The pinned views as a row of chips (the phone's Tasks screen). The one open is lit. */
export function ViewChips({ className }: { className?: string }) {
  const { views, isHiddenRef } = useStore();
  const ui = useUI();
  const open = ui.route.params.get("view");
  const pinned = views.filter((v) => v.pinned && !isHiddenRef(`view:${viewRefId(v)}`));
  if (!pinned.length) return null;
  return (
    <div data-testid="view-chips" className={cn("-mx-4 flex items-center gap-2 overflow-x-auto px-4 pb-1 [scrollbar-width:none]", className)}>
      {pinned.map((v) => <Chip key={v.name} on={open === v.name} data-testid="view-chip" icon={<Bookmark />}
        onClick={() => { location.hash = open === v.name ? "#/all" : viewHref(v); }}>{v.name}</Chip>)}
    </div>
  );
}

/** List · Week · Month on Tasks and the Calendar; it keeps the filter (design 4.5). */
export function LayoutSwitch({ f, on = "list" }: { f: Filter; on?: "list" | "week" | "month" }) {
  const to = (screen: "all" | "cal", v?: string) => { location.hash = href(screen, null, { ...(f.q.trim() ? { q: f.q } : {}), ...(v ? { v } : {}) }); };
  const seg = (id: "list" | "week" | "month", label: string, screen: "all" | "cal") => (
    <button key={id} type="button" aria-pressed={on === id} data-testid={`layout-${id}`} onClick={() => to(screen, screen === "cal" ? id : undefined)}
      className={cn("h-8 px-3 text-[13px] font-medium pointer-coarse:h-10", on === id ? "bg-fg text-black" : "text-fg-2 hover:text-fg")}>{label}</button>
  );
  return (
    <span className="inline-flex shrink-0 overflow-hidden rounded-full border border-line-strong" role="group" aria-label="Layout">
      {seg("list", "List", "all")}{seg("week", "Week", "cal")}{seg("month", "Month", "cal")}
    </span>
  );
}

/** "Save as view…" beside the filter; with a view open and its filter or sort changed, "Update view".
 *  `sort`: the screen's sort key (lib/sort), saved with the view and applied when it opens. */
export function SaveView({ f, sort: sortScreen }: { f: Filter; sort?: string }) {
  const { views, saveView, online } = useStore();
  const sorted = useSort(sortScreen ?? "");
  const sort = sortScreen ? sortToString(sorted) : undefined;
  const ui = useUI();
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const open = findView(views, ui.route.params.get("view"));
  if (!online) return null;
  if (naming) {
    const go = async () => {
      const n = name.trim();
      if (!n) return;
      if (await saveView(n, { query: f.q.trim(), pinned: true, ...(sort !== undefined ? { sort } : {}) })) { setNaming(false); setName(""); setParam("view", n, true); }
    };
    return (
      <span className="inline-flex h-8 shrink-0 items-center gap-1 rounded-full border border-line-strong pl-3 pr-1 pointer-coarse:h-10">
        <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="View name" aria-label="View name" maxLength={60}
          onKeyDown={(e) => { if (e.key === "Enter") void go(); else if (e.key === "Escape") { e.stopPropagation(); setNaming(false); } }}
          className="w-32 bg-transparent text-[13px] text-fg outline-none placeholder:text-fg-3" />
        <button type="button" aria-label="Save view" onClick={() => void go()} className="grid size-6 place-items-center rounded-full text-fg-2 hover:text-fg pointer-coarse:size-8"><Check className="size-3.5" /></button>
      </span>
    );
  }
  if (open && (!sameQuery(open.query, f.q) || (sort !== undefined && sort !== open.sort)))
    return <Chip on={false} data-testid="update-view" onClick={() => void saveView(open.name, { query: f.q.trim(), ...(sort !== undefined ? { sort } : {}) })} icon={<Bookmark />}>Update view</Chip>;
  if (!open && (f.q.trim() || sort))
    return <Chip on={false} data-testid="save-view" onClick={() => setNaming(true)} icon={<Bookmark />}>Save as view…</Chip>;
  return null;
}
