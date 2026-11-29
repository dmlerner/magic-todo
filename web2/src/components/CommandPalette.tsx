// The line (docs/design-ground-up-ui.md 4.6, UI 14). Do (Ctrl/Cmd-K, or `>` typed first in the find line): every
// verb for the selection or the task under the cursor with its keys, then commands with no object (Save view, Pause
// all jobs, Settings), every place to go (the pins first, then views, lists, tags), then matching tasks. Enter on
// nothing adds what was typed as a new task (through capture, like the capture bar). A verb that takes a value
// (Due date, List, Tags, Priority, Move to, Blocked by, a folder) becomes a chip in the same line and the line asks
// for the value: Pick, its choices in components/LinePicks.tsx. Backspace on an empty Pick goes back to Do.
import { RegexToggle } from "./RegexToggle";
import { termValue } from "@/lib/filter";
import { Command } from "cmdk";
import {
  Archive, ArrowDownUp, Bookmark, Bug, CalendarDays, Check, CornerDownLeft, CornerDownRight, CornerLeftUp, FolderClosed, Hash, Keyboard, Layers, Lock,
  EyeOff, Flag, FolderOpen, Link2, Maximize2, Minimize2, ExternalLink, ListPlus, MessageCircle, MessageSquareReply, Moon, Pause, PenLine, Pin, Plus, RefreshCw, Repeat2, RotateCcw, Search, Settings, Sparkle, Sun, Tag, Undo2, X,
} from "lucide-react";
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { listName, listValue, shownListId } from "@/data/lists";
import { chatAboutThis, listOnScreen } from "@/components/ChatAbout";
import { ancestors, children, handOrdered, isActive, isHidden, isUnread, runFor, siblingGroup } from "@/data/selectors";
import { useStore } from "@/data/store";
import type { Task } from "@/data/types";
import { bump, frecency } from "@/lib/frecency";
import { fuzzyPositions, fuzzyScore, markRuns, rank, withBoost } from "@/lib/fuzzy";
import { isRegexQuery } from "@/lib/regex";
import { useFrecency } from "@/lib/use-frecency";
import { MOD } from "@/keymap";
import { keyCaps, paletteName, priorityName, verb } from "@/verbs";
import { jobAction } from "@/data/jobs";
import { chordMap, pinHref, pinIcon } from "@/lib/pins";
import { go } from "@/lib/router";
import { useUI, type Pick, type PickVerb } from "@/ui-state";
import { PICKS, PickBody, pickStart, priorityDigit } from "./LinePicks";
import { remember } from "@/lib/lastverb";
import { listDefIcon } from "./Nav";
import { DueBadge, RepeatBadge } from "./badges";
import { Dialog, DialogContent } from "./ui/sheet";
import { Kbd } from "./ui/kbd";
import { cn } from "@/lib/utils";
import { itemRefOf, paneActions, screenRefOf, usePane } from "@/lib/usePane";

// Marks in an item's keywords (not matched as text): its frecency key, and "done".
const FK = "\u0001";
const DONE = "\u0002done";

/** `fkey`: what a pick counts toward in frecency (default: the item itself, "cmd:<value>"). */
function Item({ children, onSelect, keys, icon, value, testid, fkey, done }: { children: ReactNode; onSelect: () => void; keys?: string[]; icon: ReactNode; value: string; testid?: string; fkey?: string; done?: boolean }) {
  const k = fkey ?? `cmd:${value}`;
  return (
    <Command.Item value={value} keywords={done ? [FK + k, DONE] : [FK + k]} onSelect={() => { bump(k); onSelect(); }} data-testid={testid}
      className="flex h-11 cursor-pointer select-none items-center gap-3 rounded-lg px-3 text-[14.5px] text-fg-2 outline-none data-[selected=true]:bg-white/[0.07] data-[selected=true]:text-fg pointer-coarse:h-12 [&>svg]:size-[18px] [&>svg]:shrink-0 [&>svg]:text-fg-3">
      {icon}
      <span className="flex min-w-0 flex-1 items-center gap-3">{children}</span>
      {keys && <span className="flex gap-1">{keys.map((k) => <Kbd key={k}>{k}</Kbd>)}</span>}
    </Command.Item>
  );
}

/** The letters the query matched, marked the way fzf does. */
function Marked({ text, q }: { text: string; q: string }) {
  if (!q.trim()) return <>{text}</>;
  return <>{markRuns(text, fuzzyPositions(q, text)).map((r, i) => r.hit ? <mark key={i} className="bg-transparent font-semibold text-accent">{r.text}</mark> : r.text)}</>;
}

const group = "[&_[cmdk-group-heading]]:px-3 [&_[cmdk-group-heading]]:pb-1.5 [&_[cmdk-group-heading]]:pt-3 [&_[cmdk-group-heading]]:text-[12px] [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-3 [&_[cmdk-group-heading]]:truncate";

/** Every word must match, as typed or fuzzily (lib/fuzzy.ts: "cln tlts" finds "Clean toilets").
 *  Tasks edge out actions on the same match, done tasks drop back, and what was picked often and
 *  lately (frecency) is lifted; "Find …" always matches, last. */
function score(value: string, search: string, keywords?: string[]): number {
  if (value.startsWith("find ")) return 0.05;
  // A /regex/ (lib/regex.ts) sees a task's text without the "task " the value starts with, so /^call/ works.
  const s = fuzzyScore(search, isRegexQuery(search) && value.startsWith("task ") ? value.slice(5) : value);
  if (!s) return 0;
  const key = keywords?.find((k) => k.startsWith(FK))?.slice(1);
  const done = keywords?.includes(DONE) ? 0.8 : 1;
  return withBoost((value.startsWith("task ") ? s + 0.1 : s) * done, key ? frecency(key) : 0);
}

/** The line: one dialog, in Do or Pick mode (never both: choosing a value verb swaps Do for its Pick). On a phone it
 *  sits at the top like everywhere else, so the keyboard does not cover its choices. */
export function CommandPalette() {
  const ui = useUI();
  const open = ui.palette || !!ui.pick;
  return (
    <Dialog open={open} onOpenChange={(o) => { if (o) ui.setPalette(true); else { ui.setPalette(false); ui.setPick(null); } }}>
      <DialogContent title={ui.pick ? PICKS[ui.pick.verb].chip() : "Command palette"}>
        {ui.pick ? <PickLine key={`${ui.pick.verb} ${ui.pick.ids.join()}`} pick={ui.pick} /> : ui.palette && <DoLine />}
      </DialogContent>
    </Dialog>
  );
}

const chipCls = "inline-flex h-7 max-w-[40%] shrink-0 items-center gap-1 rounded-md px-2 text-[13px]";

/** Pick: the target (one task's title, or how many), the verb as a chip, and the value typed after it. */
function PickLine({ pick }: { pick: Pick }) {
  const ui = useUI();
  const { task, setPriority } = useStore();
  const meta = PICKS[pick.verb];
  const targets = pick.ids.map((id) => task(id)).filter((t): t is Task => !!t);
  const one = targets.length === 1 ? targets[0] : null;
  const [q, setQ] = useState(() => pickStart(pick.verb, one));
  const close = () => ui.setPick(null);
  const back = !pick.project;   // a chat's project has no task for Do to act on
  return (
    <Command loop shouldFilter={false} label={meta.label} className="flex max-h-[min(640px,76vh)] flex-col" data-editor={meta.editor}
      data-testid={pick.verb === "folder" || pick.verb === "project" ? "project-picker" : "line-pick"} data-verb={pick.verb}
      onKeyDown={(e) => {
        if (e.key === "Backspace" && !q && back && (e.target as HTMLElement).tagName === "INPUT" && (e.target as HTMLInputElement).type === "text") { e.preventDefault(); ui.openDo(); return; }
        const p = pick.verb === "priority" && !q ? priorityDigit(e.key) : null;
        if (p) { e.preventDefault(); setPriority(targets.map((t) => t.id), p.value); remember("priority", (x, st) => st.setPriority(x, p.value)); close(); }
      }}>
      <div className="flex min-h-14 shrink-0 items-center gap-2 border-b border-line px-3" data-testid="line-head">
        {one && <span className={cn(chipCls, "bg-well text-fg-2")} data-testid="line-target"><span className="truncate">{one.title}</span></span>}
        {targets.length > 1 && <span className={cn(chipCls, "bg-well text-fg-2")} data-testid="line-target">{targets.length} selected</span>}
        <span className={cn(chipCls, "bg-well font-medium text-fg")} data-testid="line-verb">
          <span className="truncate">{meta.chip()}</span>
          {back && <button type="button" aria-label="Back to all verbs" onClick={() => ui.openDo()} className="-mr-1 grid size-5 place-items-center rounded hover:bg-white/10"><X className="size-3.5" /></button>}
        </span>
        <Command.Input value={q} onValueChange={setQ} autoFocus placeholder={meta.placeholder(one, targets.length, ui.layout === "phone")} aria-label={meta.label}
          className="h-12 min-w-0 flex-1 bg-transparent text-[16px] text-fg outline-none placeholder:text-fg-3" />
        <Kbd>Esc</Kbd>
      </div>
      <PickBody pick={pick} q={q} setQ={setQ} close={close} />
    </Command>
  );
}

/** Do: verbs, commands, places and tasks, matched by what is typed. */
function DoLine() {
  const ui = useUI();
  const s = useStore();
  const { tasks, now, task, readOnly, lists, folders } = s;
  // `>` typed in the find line opens Do with what followed it (ui.openDo).
  const [q, setQ] = useState(() => { const t = ui.doText.current; ui.doText.current = ""; return t; });
  // Each keystroke selects the best match, which is at the top: show it (cmdk can leave the list
  // scrolled to where an earlier, longer result list had its selection).
  const listRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => { const el = listRef.current; if (el) requestAnimationFrame(() => { el.scrollTop = 0; }); }, [q, ui.palette]);
  const close = () => { ui.setPalette(false); setQ(""); };
  // A verb with a value: the line keeps going, now with the verb's chip.
  const pickFor = (verb: PickVerb, ids: string[]) => () => { bump(`cmd:pick ${verb}`); setQ(""); ui.setPick({ verb, ids }); };
  // Close first; an action that opens another dialog does it once this one has gone.
  const run = (f: () => void) => () => { close(); setTimeout(f, 0); };
  const sel = ui.selected.size > 1 ? [...ui.selected] : null;
  const curId = ui.selected.size === 1 ? [...ui.selected][0] : ui.cursor ?? ui.route.task;
  const cur = !sel && curId ? task(curId) : undefined;
  // Full screen, Pop out, Copy link and Hide act on the task under the cursor, else the open item, else the screen.
  const paneRef = cur ? { kind: "task" as const, id: cur.id } : itemRefOf(ui.route) ?? screenRefOf(ui.route, s.allViews);
  const pane = usePane(paneRef);
  const pins = s.pins, chords = chordMap(pins);
  const keyOf = (name: string) => { for (const [k, v] of chords) if (v.name === name && !/\d/.test(k)) return k; for (const [k, v] of chords) if (v.name === name) return k; return null; };
  const tags = [...new Set(tasks.filter((t) => !t.archived).flatMap((t) => t.tags).filter((t) => !t.startsWith("model:") && t !== "needs-alex"))].sort();
  const listParam = ui.route.screen === "all" ? termValue(ui.route.params.get("q") ?? "", "list") : null;
  const listGroup = listParam ? siblingGroup(tasks, null, listValue(listParam)) : [];
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const path = (t: Task) => { const p = t.parent ? byId.get(t.parent) : undefined; return p ? p.title : null; };
  useFrecency();
  const live = tasks.filter((t) => !t.archived);
  const taskValue = (t: Task) => `task ${t.title} ${t.id} ${t.list ?? "inbox"} ${path(t) ?? ""} ${t.tags.map((x) => "#" + x).join(" ")}`;
  // Nothing typed: the tasks opened or picked most lately, then what is due soonest.
  const recent = rank(tasks.filter((t) => isActive(t, now) && frecency(`task:${t.id}`) > 0.05), "", taskValue, (t) => frecency(`task:${t.id}`), 4);
  const suggestions = [...recent, ...tasks.filter((t) => isActive(t, now) && !t.parent && !recent.includes(t)).sort((a, b) => (a.due ?? "9999").localeCompare(b.due ?? "9999"))].slice(0, 6);
  // Typed: the best 60 of every task, ranked the way cmdk will rank them (so none is cut off early).
  const found = q ? rank(live, q, isRegexQuery(q) ? (t) => taskValue(t).slice(5) : taskValue, (t) => frecency(`task:${t.id}`) - (t.status === "done" ? 1 : 0), 60) : suggestions;
  const w = !readOnly;
  // Typing a task's title: the tasks come first, so Enter opens it.
  const titleHit = !!q.trim() && found.some((t) => isRegexQuery(q) ? fuzzyScore(q, t.title) > 0 : t.title.toLowerCase().includes(q.trim().toLowerCase()));
  const searchItem = (
    <Item value={`find everything ${q}`} icon={<Search />} keys={["/"]} testid="palette-search" onSelect={run(() => ui.findEverywhere(q))}>
      <span className="min-w-0 truncate">{q ? `Find “${q}”` : "Find"}</span>
    </Item>
  );
  const taskGroup = (
    <Command.Group heading={q ? "Tasks" : recent.length ? "Recent and coming up" : "Coming up"} className={group}>
      {found.map((t) => (
        <Item key={t.id} value={taskValue(t)} fkey={`task:${t.id}`} done={t.status === "done"} testid="palette-task"
          icon={t.status === "done" ? <Check className="!text-accent" /> : <CornerDownLeft className="opacity-0" />} onSelect={run(() => ui.open(t.id))}>
          <span className="min-w-0 truncate">
            <span className={t.status === "done" ? "text-fg-3 line-through decoration-fg-4" : undefined}><Marked text={t.title} q={q} /></span>
            {path(t) && <span className="ml-2 text-[12.5px] text-fg-3">in <Marked text={path(t)!} q={q} /></span>}
          </span>
          <span className="ml-auto flex shrink-0 items-center gap-2.5">{t.repeat && <RepeatBadge every={t.repeat.every} />}{t.status === "open" && <DueBadge task={t} now={now} />}</span>
        </Item>
      ))}
    </Command.Group>
  );

  return (
        <Command loop className="flex max-h-[min(600px,72vh)] flex-col" filter={score}
          onKeyDown={(e) => {
            // Nothing matched: Enter adds what was typed, through capture like the capture bar.
            if (e.key === "Enter" && q.trim() && !readOnly && !document.querySelector("[cmdk-item][data-selected=true]")) { e.preventDefault(); s.capture(q); close(); }
          }}>
          <div className="flex h-14 shrink-0 items-center gap-3 border-b border-line px-4">
            <Search className="size-5 shrink-0 text-fg-3" />
            <Command.Input value={q} onValueChange={setQ} autoFocus placeholder="Find tasks or type a command…" className="h-full min-w-0 flex-1 bg-transparent text-[16px] text-fg outline-none placeholder:text-fg-3" />
            <RegexToggle q={q} setQ={setQ} />
            <Kbd>Esc</Kbd>
          </div>
          <Command.List ref={listRef} className="min-h-0 flex-1 overflow-y-auto p-2">
            {titleHit && taskGroup}
            <Command.Empty className="px-3 py-8 text-center text-[14px] text-fg-3">
              Nothing found. <span className="text-fg-2">↵</span> adds “{q}” as a new task.
            </Command.Empty>

            {sel && w && (
              <Command.Group heading={`${sel.length} selected`} className={group}>
                <Item value="selection done complete" icon={<Check />} keys={keyCaps("done")} onSelect={run(() => { s.completeMany(sel); ui.clearSelect(); })}>{verb("done").name} ({sel.length})</Item>
                <Item value="selection not today snooze" icon={<Moon />} keys={keyCaps("snooze")} onSelect={run(() => ui.setSnoozeFor(sel))}>{verb("snooze").name}</Item>
                <Item value="selection move to list under" icon={<CornerDownRight />} keys={keyCaps("move")} onSelect={pickFor("move", sel)}>{verb("move").name}</Item>
                <Item value="selection due date when" icon={<CalendarDays />} keys={keyCaps("due")} onSelect={pickFor("due", sel)}>{verb("due").name}</Item>
                <Item value="selection list change" icon={<FolderClosed />} keys={keyCaps("list")} onSelect={pickFor("list", sel)}>{verb("list").name}</Item>
                <Item value="selection tags label" icon={<Tag />} keys={keyCaps("tags")} onSelect={pickFor("tags", sel)}>{verb("tags").name}</Item>
                <Item value="selection priority" icon={<Flag />} keys={keyCaps("priority")} onSelect={pickFor("priority", sel)}>{verb("priority").name}</Item>
                <Item value="selection blocked by blocker waits" icon={<Lock />} keys={keyCaps("block")} onSelect={pickFor("block", sel)}>{verb("block").name}</Item>
                <Item value="selection repeat every recurrence" icon={<Repeat2 />} keys={keyCaps("repeat")} onSelect={pickFor("repeat", sel)}>{verb("repeat").name}</Item>
                <Item value="selection add a subtask child" icon={<ListPlus />} keys={keyCaps("subtask")} onSelect={pickFor("subtask", sel)}>{verb("subtask").name}</Item>
                <Item value="selection give to claude assign" icon={<Sparkle />} keys={keyCaps("claude")} onSelect={run(() => { sel.forEach((id) => void s.edit(id, { assignee: "claude" })); ui.clearSelect(); })}>{verb("claude").name} ({sel.length})</Item>
                <Item value="selection important priority high" icon={<Flag />} onSelect={run(() => { s.setPriority(sel, "high"); ui.clearSelect(); })}>Mark {sel.length} {priorityName("high")}</Item>
                <Item value="selection someday priority low" icon={<Flag />} onSelect={run(() => { s.setPriority(sel, "low"); ui.clearSelect(); })}>Mark {sel.length} {priorityName("low")}</Item>
                <Item value="selection normal priority none" icon={<Flag />} onSelect={run(() => { s.setPriority(sel, null); ui.clearSelect(); })}>Mark {sel.length} {priorityName(null).toLowerCase()} priority</Item>
                <Item value="selection archive" icon={<Archive />} keys={keyCaps("archive")} onSelect={run(() => { s.archiveMany(sel); ui.clearSelect(); })}>{verb("archive").name} ({sel.length})</Item>
                <Item value="selection clear unselect" icon={<X />} keys={["Esc"]} onSelect={run(ui.clearSelect)}>Clear the selection</Item>
              </Command.Group>
            )}

            {cur && (
              <Command.Group heading={cur.title} className={group}>
                {ui.route.task !== cur.id && <Item value="open task" icon={<CornerDownLeft />} keys={["↵"]} onSelect={run(() => ui.open(cur.id))}>{verb("open").name}</Item>}
                {w && (cur.status === "open"
                  ? <Item value="done complete tick" icon={<Check />} keys={keyCaps("done")} onSelect={run(() => s.complete(cur.id))}>{paletteName("done")}</Item>
                  : <Item value="not done reopen undo" icon={<Undo2 />} onSelect={run(() => s.undoDone(cur.id))}>{verb("done").inverse!.name}</Item>)}
                {w && cur.status === "open" && <Item value="not today snooze later" icon={<Moon />} keys={keyCaps("snooze")} onSelect={run(() => ui.setSnoozeFor(cur.id))}>{verb("snooze").name}</Item>}
                {w && isHidden(cur, now) && cur.hide_until && !(cur.repeat && cur.due && cur.hide_until === cur.due.slice(0, 10)) &&
                  <Item value="back on the list now unsnooze" icon={<Sun />} onSelect={run(() => s.unsnooze(cur.id))}>{verb("snooze").inverse!.name}</Item>}
                {w && <Item value="due date when" icon={<CalendarDays />} keys={keyCaps("due")} onSelect={pickFor("due", [cur.id])}>{verb("due").name}</Item>}
                {w && <Item value="repeat every recurrence" icon={<Repeat2 />} keys={keyCaps("repeat")} onSelect={pickFor("repeat", [cur.id])}>{verb("repeat").name}</Item>}
                {w && !cur.parent && <Item value="list change" icon={<FolderClosed />} keys={keyCaps("list")} onSelect={pickFor("list", [cur.id])}>{verb("list").name}</Item>}
                {w && <Item value="tags label" icon={<Tag />} keys={keyCaps("tags")} onSelect={pickFor("tags", [cur.id])}>{verb("tags").name}</Item>}
                {w && <Item value="priority set" icon={<Flag />} keys={keyCaps("priority")} onSelect={pickFor("priority", [cur.id])}>{verb("priority").name}</Item>}
                {w && cur.priority !== "high" && <Item value="important priority high" icon={<Flag />} onSelect={run(() => s.setPriority([cur.id], "high"))}>Mark {priorityName("high")}</Item>}
                {w && cur.priority !== "low" && <Item value="someday priority low later" icon={<Flag />} onSelect={run(() => s.setPriority([cur.id], "low"))}>Mark {priorityName("low")}</Item>}
                {w && cur.priority && <Item value="normal priority none clear" icon={<Flag />} onSelect={run(() => s.setPriority([cur.id], null))}>{priorityName(null)} priority</Item>}
                {w && <Item value="add a subtask child" icon={<ListPlus />} keys={keyCaps("subtask")} onSelect={pickFor("subtask", [cur.id])}>{verb("subtask").name}</Item>}
                {w && <Item value="rename title edit" icon={<PenLine />} keys={keyCaps("rename")} onSelect={pickFor("rename", [cur.id])}>{verb("rename").name}</Item>}
                {w && <Item value="move to list under parent reparent" icon={<CornerDownRight />} keys={keyCaps("move")} onSelect={pickFor("move", [cur.id])}>{verb("move").name}</Item>}
                {w && cur.status === "open" && <Item value="blocked by blocker waits depends dependency" icon={<Lock />} keys={keyCaps("block")} onSelect={pickFor("block", [cur.id])}>{verb("block").name}</Item>}
                {w && (cur.assignee === "claude" || cur.assignee_cwd) && <Item value="folder project claude works in cwd" icon={<FolderOpen />} onSelect={pickFor("folder", [cur.id])}>Folder…</Item>}
                {w && <Item value="assign give claude take back" icon={<Sparkle />} keys={keyCaps("claude")} onSelect={run(() => void s.edit(cur.id, { assignee: cur.assignee === "claude" ? null : "claude" }))}>{cur.assignee === "claude" ? verb("claude").inverse!.name : verb("claude").name}</Item>}
                {cur.parent && (() => {
                  const chain = ancestors(cur, s.task);
                  const up = chain[chain.length - 1], root = chain[0];
                  return <>
                    {up && <Item value={`go up parent task ${up.title}`} icon={<CornerLeftUp />} keys={["G", "P"]} onSelect={run(() => { ui.setCursor(up.id); ui.open(up.id); })}>Up to {up.title}</Item>}
                    {root && root !== up && <Item value={`go out root top level task ${root.title}`} icon={<CornerLeftUp />} keys={["G", "O"]} onSelect={run(() => { ui.setCursor(root.id); ui.open(root.id); })}>Out to {root.title}</Item>}
                  </>;
                })()}
                <Item value="chat with claude about this task talk" icon={<MessageCircle />} keys={keyCaps("chat")} onSelect={run(() => go("chat", null, { about: cur.id }))}>{verb("chat").name} about this</Item>
                {w && (cur.assignee === "claude" || cur.chat || runFor(s.runs, cur.id)) && <Item value="reply answer claude message" icon={<MessageSquareReply />} keys={keyCaps("reply")} onSelect={pickFor("reply", [cur.id])}>{verb("reply").name}</Item>}
                {w && (() => { const r = runFor(s.runs, cur.id); return r && r.run?.finished && (isUnread(r)
                  ? <Item value="mark read seen" icon={<Check />} keys={keyCaps("seen")} onSelect={run(() => s.markSeen(cur.id, true))}>{verb("seen").name}</Item>
                  : <Item value="mark unread unseen" icon={<Undo2 />} keys={verb("seen").inverse!.keys![0]} onSelect={run(() => s.markSeen(cur.id, false))}>{verb("seen").inverse!.name}</Item>); })()}
                {w && handOrdered(children(tasks, cur.id)) && <Item value="sort subtasks by due date order" icon={<ArrowDownUp />} onSelect={run(() => s.unorder(cur.id, null))}>Sort its subtasks by due date</Item>}
                {w && cur.completed && cur.repeat && <Item value="undo last completion" icon={<RotateCcw />} onSelect={run(() => s.undoDone(cur.id))}>Undo last completion</Item>}
                <Item value="copy link url" icon={<Link2 />} keys={keyCaps("link")} onSelect={run(() => paneActions({ kind: "task", id: cur.id }, { ui, store: s }).copyLink())}>{verb("link").name}</Item>
                {w && <Item value="archive remove delete" icon={<Archive />} keys={keyCaps("archive")} onSelect={run(() => { s.archive(cur.id); if (ui.route.task === cur.id) ui.open(null); })}>{verb("archive").name}</Item>}
              </Command.Group>
            )}

            <Command.Group heading="Actions" className={group}>
              {pane.canFull && <Item value="full screen fullscreen fill window" icon={pane.isFull ? <Minimize2 /> : <Maximize2 />} keys={keyCaps("full")} testid="palette-full" onSelect={run(pane.toggleFull)}>{pane.isFull ? verb("full").inverse!.name : verb("full").name}</Item>}
              {pane.canPop && <Item value="pop out own window" icon={<ExternalLink />} keys={keyCaps("popout")} testid="palette-popout" onSelect={run(pane.popOut)}>{verb("popout").name}</Item>}
              {pane.canPin && <Item value="pin to home screen shortcut launcher" icon={<Pin />} testid="palette-pin" onSelect={run(pane.pin)}>{verb("pin").name}</Item>}
              {!cur && <Item value="copy link url permalink" icon={<Link2 />} keys={keyCaps("link")} testid="palette-link" onSelect={run(pane.copyLink)}>{verb("link").name}</Item>}
              {pane.canHide && <Item value="hide unhide out of sight" icon={<EyeOff />} keys={keyCaps("hide")} testid="palette-hide" onSelect={run(pane.toggleHidden)}>{pane.hidden ? verb("hide").inverse!.name : verb("hide").name}</Item>}
              {w && <Item value="new task add create" icon={<Plus />} keys={keyCaps("add")} onSelect={run(ui.focusCapture)}>{verb("add").name}</Item>}
              {w && <Item value="give claude a job ask" icon={<Sparkle />} onSelect={run(ui.focusCapture)}>Give Claude a job</Item>}
              {!q.trim() && searchItem}
              {!cur && !sel && (() => { const v = listOnScreen(ui.listCtx.current, ui.route.screen); return v && <Item value={`chat with claude about this list view ${v.name} talk`} icon={<MessageCircle />} keys={keyCaps("chat")} testid="palette-chat-view" onSelect={run(() => chatAboutThis({ view: v }))}>{verb("chat").name} about {v.name}</Item>; })()}
              {w && listParam && handOrdered(listGroup) && <Item value="sort list by due date order" icon={<ArrowDownUp />} onSelect={run(() => s.unorder(null, listValue(listParam)))}>Sort {listName(listParam)} by due date</Item>}
              {ui.layout !== "phone" && ui.selected.size === 0 && ui.visibleIds.current.length > 0 && <Item value="select all every task shown" icon={<Layers />} keys={[MOD, "A"]} onSelect={run(ui.selectAll)}>Select every task shown</Item>}
              {w && s.online && ui.route.screen === "all" && <Item value="save view as name this find" icon={<Bookmark />} onSelect={() => { setQ(""); ui.setPick({ verb: "saveview", ids: [] }); }}>Save view…</Item>}
              {w && <Item value="pause all claude jobs stop" icon={<Pause />} onSelect={run(async () => {
                if (!window.confirm("Pause all Claude jobs? Running sessions are stopped and nothing starts until you resume.")) return;
                const err = await jobAction("pause-all");
                s.notify(err ? { tone: "error", title: "Couldn't pause the jobs", detail: err } : { tone: "info", title: "All Claude jobs paused", detail: "Resume them on the Claude screen." });
              })}>Pause all jobs</Item>}
              <Item value="go hidden unhide hidden items" icon={<EyeOff />} testid="palette-hidden" onSelect={run(() => go("hidden"))}>Hidden</Item>
              <Item value="settings preferences" icon={<Settings />} keys={["G", "S"]} onSelect={run(() => go("settings"))}>Settings</Item>
              <Item value="projects backlog eta how long" icon={<FolderOpen />} onSelect={run(() => go("projects"))}>Projects</Item>
              <Item value="keyboard shortcuts help keys" icon={<Keyboard />} keys={["?"]} onSelect={run(() => ui.setHelp(true))}>{ui.layout === "phone" ? "Gestures" : "Keyboard shortcuts"}</Item>
              <Item value="report a bug idea problem feedback ticket" icon={<Bug />} keys={["!"]} testid="palette-report" onSelect={run(() => ui.setReport(true))}>Report a bug…</Item>
              <Item value="refresh reload sync" icon={<RefreshCw />} onSelect={run(s.refresh)}>Refresh</Item>
            </Command.Group>

            <Command.Group heading="Go to" className={group}>
              {pins.map((v) => {
                const Icon = pinIcon(v), k = keyOf(v.name);
                return <Item key={`pin:${v.name}`} value={`go view ${v.name}`} icon={<Icon />} keys={k ? ["G", k.toUpperCase()] : undefined} testid="palette-go" onSelect={run(() => { location.hash = pinHref(v); })}>{v.name}</Item>;
              })}
              {s.allViews.filter((v) => !v.pinned).map((v) => {
                const Icon = pinIcon(v);
                return (
                  <Item key={`view:${v.name}`} value={`go view ${v.name}`} icon={<Icon />} testid="palette-go" onSelect={run(() => { location.hash = pinHref(v); })}>
                    {v.name}<span className="ml-auto text-[12.5px] text-fg-3">view</span>
                  </Item>
                );
              })}
              {lists.map((l) => {
                const Icon = listDefIcon(l);
                const n = tasks.filter((t) => !t.parent && isActive(t, now) && shownListId(t, folders) === l.id).length;
                return (
                  <Item key={l.id} value={`go list ${l.name}`} icon={<Icon />} onSelect={run(() => go("all", null, { q: `list:${l.id}` }))}>
                    {l.name}<span className="ml-auto text-[12.5px] text-fg-3 tnum">{n}</span>
                  </Item>
                );
              })}
              {tags.map((t) => (
                <Item key={t} value={`go tag #${t}`} icon={<Hash />} onSelect={run(() => go("all", null, { q: `#${t}` }))}>#{t}</Item>
              ))}
            </Command.Group>
            {!titleHit && taskGroup}
            {q.trim() && <Command.Group heading="Find" className={group}>{searchItem}</Command.Group>}
          </Command.List>
          <div className="flex h-10 shrink-0 items-center gap-4 border-t border-line px-4 text-[12px] text-fg-3">
            <span className="flex items-center gap-1.5 pointer-coarse:hidden"><Kbd>↑</Kbd><Kbd>↓</Kbd>move</span>
            <span className="flex items-center gap-1.5 pointer-coarse:hidden"><Kbd>↵</Kbd>run</span>
            <span className="flex items-center gap-1.5 pointer-coarse:hidden"><Kbd>?</Kbd>all keys</span>
            <span className="ml-auto">{tasks.filter((t) => !t.parent && isActive(t, now)).length} open tasks</span>
          </div>
        </Command>
  );
}
