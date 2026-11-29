// Browse (docs/design-ground-up-ui.md 4.2): the line with nothing typed. It lists the places in the desktop sidebar's
// order (docs/design-declutter.md 4.4): the first five pins and Projects, then the folds More (the other pins, the
// unpinned views, History, the dashboard), Lists and Tags, sharing the sidebar's open/closed state; then the system
// pages. Typing opens every fold, so the whole set is narrowed. It opens from a screen's title, the find button and a pull
// down (usePullToBrowse). Dragging a pin changes the bar, the rail, the sidebar and the chords, because all four read the
// same pinned list. Enter opens the first match; "Search everything" goes to the Search screen until the line replaces it.
import { Command } from "cmdk";
import { Bug, ChevronRight, ExternalLink, EyeOff, FolderOpen, Hand, Hash, History as HistoryIcon, Pin, PinOff, Search, Settings, Command as CommandIcon, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { isShown, indexById } from "@/data/selectors";
import { useStore } from "@/data/store";
import { viewRefId, type SavedView } from "@/data/views";
import { fuzzyScore } from "@/lib/fuzzy";
import { BAR_PINS, PRIMARY_PINS, chordMap, pinHref, pinIcon, pinOn } from "@/lib/pins";
import { useNavLists, useNavMore, useNavTags } from "@/lib/prefs";
import { href } from "@/lib/router";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { listDefIcon, pinCount, useCounts } from "./Nav";
import { flatNodes, NodeCount, nodeHref, nodeIcon, nodeTitle, useListTree, visibleNodes } from "./ListTree";
import { Dialog, DialogContent } from "./ui/sheet";

const heading = "[&_[cmdk-group-heading]]:px-3 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:pt-3 [&_[cmdk-group-heading]]:text-[12px] [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-3";

function Row({ value, icon: Icon, children, onSelect, count, tone, lead, extra, testid, className, ...rest }: { value: string; icon?: LucideIcon; children: ReactNode; onSelect: () => void; count?: number | string; tone?: string; lead?: ReactNode; extra?: ReactNode; testid?: string; className?: string } & Record<string, unknown>) {
  return (
    <Command.Item value={value} onSelect={onSelect} data-testid={testid} {...rest}
      className={cn("flex h-11 cursor-pointer select-none items-center gap-3 rounded-lg px-3 text-[14.5px] text-fg-2 outline-none data-[selected=true]:bg-white/[0.07] data-[selected=true]:text-fg pointer-coarse:h-12 [&>svg]:size-[18px] [&>svg]:shrink-0 [&>svg]:text-fg-3", className)}>
      {lead}
      {Icon && <Icon />}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {count !== undefined && count !== 0 && <span className={cn("text-[12.5px] tnum", "text-fg-3")}>{count}</span>}
      {extra}
    </Command.Item>
  );
}

/** A fold in Browse (More, Lists, Tags), like the sidebar's: a row that opens or closes it, and its rows while open.
 *  With something typed every fold is open and its label is the group's heading, so the whole set is narrowed. */
function BrowseFold({ label, open, typed, onToggle, count, testid, children }: { label: string; open: boolean; typed: boolean; onToggle: () => void; count?: number; testid: string; children: ReactNode }) {
  if (typed) return <Command.Group heading={label} className={heading}>{children}</Command.Group>;
  return (
    <Command.Group className="pt-1" data-testid={testid} data-open={open || undefined}>
      <Command.Item value={`fold ${label}`} onSelect={onToggle} aria-expanded={open} data-testid={`${testid}-toggle`}
        className="flex h-10 cursor-pointer select-none items-center gap-1.5 rounded-lg px-3 text-[13px] font-semibold text-fg-3 outline-none data-[selected=true]:bg-white/[0.07] data-[selected=true]:text-fg-2 pointer-coarse:h-11">
        <ChevronRight className={cn("size-4 shrink-0 transition-transform duration-150", open && "rotate-90")} />
        <span className="flex-1 truncate">{label}</span>
        {!open && count !== undefined && count > 0 && <span className="text-[12.5px] font-normal text-fg-4 tnum">{count}</span>}
      </Command.Item>
      {open && children}
    </Command.Group>
  );
}

export function Browse() {
  const ui = useUI();
  const s = useStore();
  const { tasks, lists, now, pins, allViews, saveView, readOnly, isHiddenRef } = s;
  const tree = useListTree();
  const counts = useCounts();
  const [q, setQ] = useState("");
  const [drag, setDrag] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const dragging = useRef<string | null>(null);   // set at once: a dragover can come before the re-render that sets `drag`
  const close = () => ui.setBrowse(false);
  useEffect(() => { if (!ui.browse) { setQ(""); setDrag(null); setOver(null); } }, [ui.browse]);

  const byId = indexById(tasks);
  const open = tasks.filter((t) => !t.parent && !t.chat && isShown(t, byId, now));
  const tags = [...new Set(tasks.filter((t) => !t.archived).flatMap((t) => t.tags).filter((t) => !t.startsWith("model:") && t !== "needs-alex"))].sort();
  const chords = chordMap(pins);
  const unpinned = allViews.filter((v) => !v.pinned && !isHiddenRef(`view:${viewRefId(v)}`)).sort((a, b) => a.position - b.position);
  const go = (to: string) => () => { close(); location.hash = to; };
  const typed = q.trim().length > 0;
  const primary = pins.slice(0, PRIMARY_PINS), rest = pins.slice(PRIMARY_PINS);
  const [moreOpen, setMoreOpen] = useNavMore();
  const [listsOpen, setListsOpen] = useNavLists();
  const [tagsOpen, setTagsOpen] = useNavTags();
  // as in the sidebar, the place on screen is never folded away
  const moreShown = moreOpen || rest.some((v) => pinOn(ui.route, v)) || unpinned.some((v) => pinOn(ui.route, v)) || ui.route.screen === "history" || ui.route.screen === "hidden";

  // Drop the dragged pin on another: it takes that place (after it when moving down).
  const drop = (target: SavedView) => {
    const moved = pins.find((v) => v.name === dragging.current);
    dragging.current = null;
    setDrag(null); setOver(null);
    if (!moved || moved.name === target.name || readOnly) return;
    const ordered = [...allViews].sort((a, b) => a.position - b.position || a.name.localeCompare(b.name));
    const down = pins.indexOf(moved) < pins.indexOf(target);
    const without = ordered.filter((v) => v.name !== moved.name);
    const at = without.findIndex((v) => v.name === target.name) + (down ? 1 : 0);
    void saveView(moved.name, { pinned: true, position: at + 1 });
  };
  const toggle = (v: SavedView) => (e: { stopPropagation: () => void }) => { e.stopPropagation(); if (!readOnly) void saveView(v.name, { pinned: !v.pinned }); };

  const pinRow = (v: SavedView, i: number) => {
    const c = v.builtin ? pinCount(v, counts, open.length) : {};
    const letter = v.key && chords.get(v.key) === v ? v.key : "";
    return (
      <div key={v.name}>
        <Row value={`pin ${v.name}`} icon={pinIcon(v)} onSelect={go(pinHref(v))} count={c.count} tone={c.tone} testid="browse-pin"
          draggable={!typed && !readOnly} onDragStart={(e: React.DragEvent) => { dragging.current = v.name; setDrag(v.name); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", v.name); }}
          onDragOver={(e: React.DragEvent) => { if (dragging.current) { e.preventDefault(); setOver(v.name); } }} onDrop={(e: React.DragEvent) => { e.preventDefault(); drop(v); }}
          onDragEnd={() => { setDrag(null); setOver(null); }}
          lead={<span className="w-4 shrink-0 text-center font-mono text-[12px] text-fg-4" title={letter ? `G ${letter.toUpperCase()}` : undefined}>{i < 9 ? i + 1 : ""}</span>}
          extra={<button type="button" aria-label={`Unpin ${v.name}`} onClick={toggle(v)} className="grid size-8 place-items-center rounded-md text-fg-4 hover:bg-white/[0.06] hover:text-fg-2"><PinOff className="size-4" /></button>}
          className={cn(over === v.name && drag !== v.name && "ring-1 ring-accent", drag === v.name && "opacity-50")}>{v.name}</Row>
        {i === BAR_PINS - 1 && !typed && pins.length > BAR_PINS && <div className="my-1 flex items-center gap-2 px-3 text-[11px] text-fg-4" data-testid="browse-bar-line"><span className="h-px flex-1 bg-line" />on the bar above<span className="h-px flex-1 bg-line" /></div>}
      </div>
    );
  };

  return (
    <Dialog open={ui.browse} onOpenChange={ui.setBrowse}>
      <DialogContent title="Browse" className="top-[6vh] sm:top-[10vh]">
        <Command loop className="flex max-h-[min(640px,84vh)] flex-col" filter={(value, search) => value.startsWith("find ") ? 0.05 : fuzzyScore(search, value)} data-testid="browse">
          <div className="flex h-14 shrink-0 items-center gap-3 border-b border-line px-4">
            <Search className="size-[18px] shrink-0 text-fg-3" />
            <Command.Input value={q} onValueChange={setQ} placeholder="Find or go to…" aria-label="Find or go to" className="h-full min-w-0 flex-1 bg-transparent text-[16px] text-fg outline-none placeholder:text-fg-3" />
          </div>
          <Command.List className="min-h-0 flex-1 overflow-y-auto p-2">
            <Command.Empty className="px-3 py-6 text-center text-[14px] text-fg-3">Nothing matches.</Command.Empty>
            <Command.Group heading="Places" className={heading} data-testid="browse-primary">
              {primary.map(pinRow)}
              <Row value="projects backlog eta" icon={FolderOpen} onSelect={go(href("projects"))} testid="browse-projects">Projects</Row>
            </Command.Group>
            <BrowseFold label="More" open={moreShown} typed={typed} onToggle={() => setMoreOpen(!moreShown)} testid="browse-more">
              {rest.map((v, i) => pinRow(v, i + PRIMARY_PINS))}
              {unpinned.map((v) => (
                <Row key={v.name} value={`view ${v.name}`} icon={pinIcon(v)} onSelect={go(pinHref(v))} testid="browse-view"
                  extra={<button type="button" aria-label={`Pin ${v.name}`} onClick={toggle(v)} className="grid size-8 place-items-center rounded-md text-fg-4 hover:bg-white/[0.06] hover:text-fg-2"><Pin className="size-4" /></button>}>{v.name}</Row>
              ))}
              {!allViews.some((v) => v.builtin && v.slug === "history") && <Row value="history" icon={HistoryIcon} onSelect={go(href("history"))} testid="browse-history">History</Row>}
              {(s.refStates.some((r) => r.hidden && !r.scope) || ui.route.screen === "hidden") && <Row value="hidden" icon={EyeOff} onSelect={go(href("hidden"))} testid="browse-hidden">Hidden</Row>}
              <Row value="activity dashboard" icon={ExternalLink} onSelect={() => { close(); window.open("http://d/dash", "_blank", "noopener"); }} testid="browse-dash">Activity dashboard</Row>
            </BrowseFold>
            {lists.length > 0 && (
              <BrowseFold label="Lists" open={listsOpen} typed={typed} onToggle={() => setListsOpen(!listsOpen)} count={tree.plain.length + tree.nodes.length} testid="browse-lists">
                {tree.plain.map((l) => (
                  <Row key={l.id} value={`list ${l.name}`} icon={listDefIcon(l)} count={l.count} onSelect={go(href("all", null, { q: `list:${l.id}` }))} testid="browse-list">{l.name}</Row>
                ))}
                {/* the folder tree (todo 84aj): folding rows; with something typed every node, flat, by its path */}
                {(typed ? flatNodes(tree.nodes) : visibleNodes(tree.nodes, tree.shown)).map(({ n, depth }) => {
                  const kids = n.children.length > 0, unfolded = kids && tree.shown(n);
                  return (
                    <Row key={n.id} value={`list ${n.rel ?? n.name} ${n.name}`} icon={nodeIcon(n, depth)} onSelect={go(nodeHref(n))} testid="browse-node" data-node={n.id}
                      style={typed ? undefined : { paddingLeft: 12 + depth * 16 }} title={nodeTitle(n)}
                      lead={typed ? undefined : kids ? (
                        <button type="button" aria-label={`${unfolded ? "Fold" : "Open"} ${n.name}`} aria-expanded={unfolded} data-testid="browse-node-fold"
                          onClick={(e) => { e.stopPropagation(); tree.toggle(n); }} onPointerDown={(e) => e.stopPropagation()}
                          className="-ml-1.5 grid size-8 shrink-0 place-items-center rounded-md text-fg-4 hover:bg-white/[0.06] hover:text-fg-2">
                          <ChevronRight className={cn("size-4 transition-transform duration-150", unfolded && "rotate-90")} />
                        </button>
                      ) : <span className="-ml-1.5 w-8 shrink-0" />}
                      extra={<NodeCount n={n} />}>{typed ? n.rel || n.name : n.name}</Row>
                  );
                })}
                {!typed && <Row value="list show empty folders" onSelect={() => tree.setAll(!tree.all)} testid="browse-tree-all" className="h-9 text-[12.5px] text-fg-4 pointer-coarse:h-11">{tree.all ? "Hide empty folders" : "Show empty folders"}</Row>}
              </BrowseFold>
            )}
            {tags.length > 0 && (
              <BrowseFold label="Tags" open={tagsOpen} typed={typed} onToggle={() => setTagsOpen(!tagsOpen)} count={tags.length} testid="browse-tags">
                {tags.map((t) => <Row key={t} value={`tag #${t}`} icon={Hash} onSelect={go(href("all", null, { q: `#${t}` }))} testid="browse-tag">#{t}</Row>)}
              </BrowseFold>
            )}
            <Command.Group heading="System" className={heading}>
              <Row value="system settings" icon={Settings} onSelect={go(href("settings"))} testid="browse-settings">Settings</Row>
              <Row value="system commands palette" icon={CommandIcon} onSelect={() => { close(); ui.setPalette(true); }} testid="browse-commands">Commands</Row>
              <Row value="system report a bug idea feedback" icon={Bug} onSelect={() => { close(); ui.setReport(true); }} testid="browse-report">Report a bug…</Row>
              <Row value="system gestures keys shortcuts help" icon={Hand} onSelect={() => { close(); ui.setHelp(true); }} testid="browse-help">Gestures and keys</Row>
            </Command.Group>
            {typed && (
              <Command.Group heading="Find" className={heading}>
                <Row value={`find ${q}`} icon={Search} testid="browse-search" onSelect={() => { close(); ui.findEverywhere(q); }}>Find “{q}”</Row>
              </Command.Group>
            )}
          </Command.List>
        </Command>
      </DialogContent>
    </Dialog>
  );
}

/** After `g`: the letters that go somewhere, so Alex does not have to remember them. It listens on its own (a state in
 *  the shared UI context would re-render the whole app on every `g`). */
export function ChordHint() {
  const { pins } = useStore();
  const [on, setOn] = useState(false);
  useEffect(() => {
    let t = 0;
    const key = (e: KeyboardEvent) => {
      window.clearTimeout(t);
      const el = e.target as HTMLElement;
      const typing = !!el.closest?.("input, textarea, select, [contenteditable], [role=dialog], [role=menu], [role=listbox]");
      if (e.key === "g" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) { setOn(true); t = window.setTimeout(() => setOn(false), 900); } else setOn(false);
    };
    window.addEventListener("keydown", key);
    return () => { window.removeEventListener("keydown", key); window.clearTimeout(t); };
  }, []);
  if (!on) return null;
  const chords = chordMap(pins);
  const rows = pins.slice(0, 9).map((v, i) => ({ v, k: v.key && chords.get(v.key) === v ? v.key.toUpperCase() : String(i + 1) }));
  const cap = "inline-flex h-[22px] min-w-[22px] items-center justify-center rounded-[6px] border border-line-strong bg-well px-1.5 font-mono text-[11.5px] text-fg-2";
  return (
    <div data-testid="chord-hint" className="pointer-events-none fixed bottom-6 left-1/2 z-50 -translate-x-1/2 rounded-xl border border-line-strong bg-overlay px-4 py-3 shadow-[0_20px_60px_-10px_rgba(0,0,0,0.9)]">
      <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-[13px] text-fg-2">
        {rows.map(({ v, k }) => <div key={v.name} className="flex items-center gap-2"><kbd className={cap}>{k}</kbd>{v.name}</div>)}
        <div className="flex items-center gap-2"><kbd className={cap}>S</kbd>Settings</div>
      </div>
    </div>
  );
}

/** Pull the list down from its top (phone): opens Browse. Touch only; a mostly vertical drag of 90 px or more. */
export function usePullToBrowse(el: HTMLElement | null, onPull: () => void) {
  const cb = useRef(onPull);
  cb.current = onPull;
  useEffect(() => {
    if (!el) return;
    let y0 = 0, x0 = 0, live = false, fired = false;
    const start = (e: TouchEvent) => { live = el.scrollTop <= 0 && e.touches.length === 1 && !document.querySelector("[role=dialog]"); fired = false; y0 = e.touches[0].clientY; x0 = e.touches[0].clientX; };
    const move = (e: TouchEvent) => {
      if (!live || fired) return;
      const dy = e.touches[0].clientY - y0, dx = Math.abs(e.touches[0].clientX - x0);
      if (el.scrollTop > 0 || dy < 0) { live = false; return; }
      if (dy >= 90 && dy > dx * 2) { fired = true; cb.current(); }
    };
    el.addEventListener("touchstart", start, { passive: true });
    el.addEventListener("touchmove", move, { passive: true });
    return () => { el.removeEventListener("touchstart", start); el.removeEventListener("touchmove", move); };
  }, [el]);
}
