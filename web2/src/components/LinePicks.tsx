// The line's Pick mode (docs/design-ground-up-ui.md 4.6): a verb that takes a value sits in the line as a chip,
// and these are its choices, matched by what is typed after it. One component for what were the Move and
// "Waits for…" dialogs, the project picker, the date picker, the tag editor, the list and priority pickers: each body
// below renders cmdk items (the line, components/CommandPalette.tsx, owns the input and the dialog). Every one
// takes the selection as well as one task. Names come from src/verbs.ts (tests/verbs.test.ts reads this file).
import { Command } from "cmdk";
import { Bookmark, CalendarDays, Check, CornerDownRight, FolderGit2, Hash, ListPlus, Lock, MessageSquareReply, PenLine, Plus, Repeat2, Sparkle, TextCursorInput, X } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { folderLabel, INBOX, listName, listValue, movableLists, shownListId } from "@/data/lists";
import type { Spot } from "@/data/order";
import { useStore, type Store } from "@/data/store";
import type { Task } from "@/data/types";
import { addDays, clock, dayOf, parse, repeatLabel, shortDate, weekday } from "@/lib/dates";
import { remember } from "@/lib/lastverb";
import { bump, frecency } from "@/lib/frecency";
import { fuzzyScore, rank } from "@/lib/fuzzy";
import { hidingAfterMove } from "@/lib/hiding";
import { pickDays } from "@/lib/pickday";
import { setParam } from "@/lib/router";
import { useFrecency } from "@/lib/use-frecency";
import { cn } from "@/lib/utils";
import { useUI, type Pick, type PickVerb } from "@/ui-state";
import { PRIORITIES, shortName, verb } from "@/verbs";
import { listIcon } from "./Nav";
import { pickedProject, useRankedProjects } from "./ProjectPicker";
import { Kbd } from "./ui/kbd";

export const optionCls = "flex min-h-11 cursor-pointer select-none items-center gap-3 rounded-lg px-3 py-1.5 text-[14.5px] text-fg-2 outline-none data-[selected=true]:bg-white/[0.07] data-[selected=true]:text-fg data-[disabled=true]:cursor-default data-[disabled=true]:opacity-60 pointer-coarse:min-h-12 [&>svg]:size-[18px] [&>svg]:shrink-0 [&>svg]:text-fg-3";
export const groupCls = "[&_[cmdk-group-heading]]:px-3 [&_[cmdk-group-heading]]:pb-1.5 [&_[cmdk-group-heading]]:pt-3 [&_[cmdk-group-heading]]:text-[12px] [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-fg-3 [&_[cmdk-group-heading]]:truncate";
const listCls = "min-h-0 flex-1 overflow-y-auto p-2";
const field = "h-10 min-w-0 rounded-lg bg-well px-2.5 text-[14px] text-fg outline-none shadow-[inset_0_0_0_1px_var(--color-line-strong)] [color-scheme:dark]";

/** What each pick is called: its chip (a verb's name, from the table), the editor name tests and the task page
 *  look for (`data-editor`), and the input's words. */
export const PICKS: Record<PickVerb, { chip: () => string; editor: string; label: string; placeholder: (one: Task | null, n: number, phone: boolean) => string }> = {
  move: { chip: () => verb("move").name, editor: "Move to", label: "Move to",
    placeholder: (one, n, phone) => one ? (phone ? verb("move").name : `Move “${one.title}” to…`) : `Move ${n} tasks to…` },
  block: { chip: () => verb("block").name, editor: shortName("block"), label: "Waits for",
    placeholder: (one, n, phone) => one && !phone ? `“${one.title}” waits for…` : n > 1 ? `${n} tasks waits for…` : "Waits for…" },
  due: { chip: () => verb("due").name, editor: shortName("due"), label: "When", placeholder: () => "fri, tomorrow 5pm, nov 20, 3d…" },
  tags: { chip: () => verb("tags").name, editor: verb("tags").help!.label, label: "Add tags", placeholder: () => "Add tags (comma or space)" },
  list: { chip: () => verb("list").name, editor: verb("list").help!.label, label: verb("list").help!.label, placeholder: () => "A list, or a new one" },
  priority: { chip: () => verb("priority").name, editor: shortName("priority"), label: shortName("priority"), placeholder: () => "1, 2 or 3" },
  folder: { chip: () => "Folder…", editor: "Folder", label: "Project", placeholder: () => "A project, or ~/gdrive/life/…" },
  project: { chip: () => "Project…", editor: "Project", label: "Project", placeholder: () => "Find a project…" },
  saveview: { chip: () => "Save view…", editor: "Save view", label: "View name", placeholder: () => "A name for this view" },
  repeat: { chip: () => verb("repeat").name, editor: verb("repeat").help!.label, label: "Repeat every", placeholder: () => "3w, 10d, 2 months…" },
  reply: { chip: () => verb("reply").name, editor: verb("reply").name, label: verb("reply").name, placeholder: (one, n) => one ? `Reply to “${one.title}”` : `Reply to ${n} tasks` },
  subtask: { chip: () => verb("subtask").name, editor: verb("subtask").name, label: "Subtask", placeholder: (one, n) => one ? `A subtask of “${one.title}”` : `A subtask of each of ${n} tasks` },
  rename: { chip: () => verb("rename").name, editor: verb("rename").name, label: "Title", placeholder: () => "A new title" },
};

/** The line's text as a pick opens: Rename starts from the title. */
export const pickStart = (verb: PickVerb, one: Task | null): string => (verb === "rename" && one ? one.title : "");

/** The tasks behind `ids` as they are in `st` now. */
const tasksOf = (st: Store, ids: string[]): Task[] => ids.map((id) => st.task(id)).filter((t): t is Task => !!t);

export type PickProps = { pick: Pick; q: string; setQ: (q: string) => void; close: () => void };

/** The body of one pick. */
export function PickBody(p: PickProps) {
  switch (p.pick.verb) {
    case "move": return <MovePick {...p} />;
    case "block": return <BlockPick {...p} />;
    case "due": return <DuePick {...p} />;
    case "tags": return <TagsPick {...p} />;
    case "list": return <ListPick {...p} />;
    case "priority": return <PriorityPick {...p} />;
    case "folder": case "project": return <ProjectPick {...p} />;
    case "saveview": return <SaveViewPick {...p} />;
    case "repeat": return <RepeatPick {...p} />;
    case "reply": return <ReplyPick {...p} />;
    case "subtask": return <SubtaskPick {...p} />;
    case "rename": return <RenamePick {...p} />;
  }
}

/** The tasks a pick is for, as they are now (one that has gone since is dropped). */
function useTargets(pick: Pick): Task[] {
  const { task } = useStore();
  return pick.ids.map((id) => task(id)).filter((t): t is Task => !!t);
}

function Empty({ children }: { children: ReactNode }) {
  return <Command.Empty className="px-3 py-8 text-center text-[14px] text-fg-3">{children}</Command.Empty>;
}

// --- Move to… ------------------------------------------------------------------------------------

/** The end of a list, the top level, a day, or under another task. Through store.place, so it shows at once and
 *  the toast can undo it. */
function MovePick({ pick, q, close }: PickProps) {
  const ui = useUI();
  const { tasks, lists: have, folders, place, task, moveToDay, now } = useStore();
  const lists = useMemo(() => movableLists(have, folders), [have, folders]);
  const [day, setDay] = useState("");
  const moving = useTargets(pick);
  const ids = moving.map((t) => t.id);
  const one = moving.length === 1 ? moving[0] : null;
  // Not under itself or its own subtasks (the server refuses that too).
  const banned = useMemo(() => {
    const out = new Set(ids);
    for (let grew = true; grew;) {
      grew = false;
      for (const t of tasks) if (t.parent && out.has(t.parent) && !out.has(t.id)) { out.add(t.id); grew = true; }
    }
    return out;
  }, [tasks, ids.join()]); // eslint-disable-line react-hooks/exhaustive-deps
  const fr = useFrecency();
  // Ranked here (the line does not filter a pick): fuzzy over every open task, the best 60, recent first.
  const options = useMemo(() => rank(tasks.filter((t) => !t.archived && t.status === "open" && !banned.has(t.id)), q,
    (t) => `${t.title} ${t.id}`, (t) => frecency(`task:${t.id}`), q.trim() ? 60 : 40), [tasks, banned, q, fr]); // eslint-disable-line react-hooks/exhaustive-deps
  const shownLists = rank(lists, q, (l) => `list ${l.name}`, (l) => frecency(`list:${l.id}`));
  const today = dayOf(now);
  const canDay = moving.length > 0 && moving.every((t) => t.status === "open");
  const dayLoad = (d: string) => tasks.filter((t) => t.status === "open" && !t.archived && t.due && dayOf(t.due) === d).length;
  const toDay = (d: string) => { moveToDay(ids, d); remember("move", (x, st) => st.moveToDay(x, d)); if (ids.length > 1) ui.clearSelect(); close(); };
  const nextMonday = addDays(today, 8 - (parse(today).getDay() || 7));
  const go = (spot: Spot) => {
    if ("into" in spot && spot.into) bump(`task:${spot.into}`);
    if ("end" in spot && spot.end) bump(`list:${spot.end}`);
    place(ids, spot); remember("move", (x, st) => st.place(x.filter((y) => !("into" in spot) || y !== spot.into), spot)); if (ids.length > 1) ui.clearSelect(); close();
  };
  const newList = q.trim().toLowerCase();
  const parentOf = one?.parent ? task(one.parent) : undefined;
  return <>
    {canDay && (
      <div className="shrink-0 border-b border-line px-3 py-2" data-testid="move-days">
        <div className="grid grid-cols-7 gap-1">
          {Array.from({ length: 7 }, (_, i) => addDays(today, i)).map((d) => (
            <button key={d} type="button" data-testid={`move-day-${d}`} onClick={() => toDay(d)} aria-label={`${d === today ? "Today" : weekday(d, true)} ${parse(d).getDate()}`}
              className="flex h-[60px] flex-col items-center justify-center gap-0.5 rounded-lg border border-line text-fg-2 active:bg-white/[0.07] hover:bg-white/[0.05]">
              <span className="text-[10.5px] font-medium text-fg-3">{d === today ? "Now" : weekday(d).slice(0, 3)}</span>
              <span className="text-[16px] font-semibold leading-none text-fg tnum">{parse(d).getDate()}</span>
              <span className="text-[10.5px] text-fg-3 tnum">{dayLoad(d) || "\u00a0"}</span>
            </button>
          ))}
        </div>
        <div className="mt-2 flex items-center gap-2">
          <button type="button" data-testid="move-next-week" onClick={() => toDay(nextMonday)} className="h-10 rounded-lg px-3 text-[14px] text-fg-2 shadow-[inset_0_0_0_1px_var(--color-line-strong)]">Next week</button>
          <input type="date" aria-label="Move to date" min={today} value={day} onChange={(e) => setDay(e.target.value)} onKeyDown={(e) => e.stopPropagation()} className={cn(field, "flex-1")} />
          <button type="button" disabled={!day || day < today} onClick={() => toDay(day)} className="h-10 rounded-lg bg-accent px-3 text-[14px] font-semibold text-accent-ink disabled:bg-well disabled:text-fg-4">Set</button>
        </div>
      </div>
    )}
    <Command.List className={listCls}>
      <Empty>No list or open task matches.</Empty>
      {one && parentOf && fuzzyScore(q, `top level out of ${parentOf.title}`) > 0 && (
        <Command.Group heading="Out of a parent" className={groupCls}>
          <Command.Item value={`top level out of ${parentOf.title}`} onSelect={() => go({ after: parentOf.id })} className={optionCls}>
            <CornerDownRight className="rotate-180" /><span className="min-w-0 flex-1 truncate">Out of “{parentOf.title}”, just after it</span>
          </Command.Item>
        </Command.Group>
      )}
      <Command.Group heading="Lists (at the end, top level)" className={groupCls}>
        {shownLists.map((l) => {
          const Icon = l.folder ? FolderGit2 : listIcon(l.id);
          return (
            <Command.Item key={l.id} value={`list ${l.name}`} onSelect={() => go({ end: l.id })} className={optionCls} data-folder={l.folder ?? undefined}>
              <Icon /><span className="min-w-0 flex-1 truncate">{l.name}</span>
              {l.folder && <span className="max-w-[40%] truncate text-[12.5px] text-fg-3">{folderLabel(l.folder)}</span>}
              {one && !one.parent && shownListId(one, folders) === l.id && <Check className="!text-accent" />}
            </Command.Item>
          );
        })}
        {newList && !lists.some((l) => l.id === newList) && (
          <Command.Item value={`list new ${q}`} onSelect={() => go({ end: newList })} className={optionCls}>
            <Plus /><span className="min-w-0 flex-1 truncate">New list “{listName(newList)}”</span>
          </Command.Item>
        )}
      </Command.Group>
      <Command.Group heading="Under a task" className={groupCls}>
        {options.map((t) => (
          <Command.Item key={t.id} value={`${t.title} ${t.id}`} onSelect={() => go({ into: t.id })} className={optionCls}>
            <CornerDownRight /><span className="min-w-0 flex-1 truncate">{t.title}</span>
            <span className="text-[12.5px] text-fg-3">{listName(t.list)}</span>
            {one && t.id === one.parent && <Check className="!text-accent" />}
          </Command.Item>
        ))}
      </Command.Group>
    </Command.List>
  </>;
}

// --- Blocked by… ---------------------------------------------------------------------------------

/** A task the open ones have to wait for: open tasks only, not one of them, not one already listed, and not
 *  one that waits on them (a cycle: the server refuses those too). */
function BlockPick({ pick, q, close }: PickProps) {
  const store = useStore();
  const { tasks } = store;
  const targets = useTargets(pick).filter((t) => t.status === "open");
  const key = targets.map((t) => t.id).join();
  const banned = useMemo(() => {
    const waiting = new Set(targets.map((t) => t.id));   // everything that waits on them, directly or through others
    for (let grew = true; grew;) {
      grew = false;
      for (const x of tasks) if (!waiting.has(x.id) && (x.blocked_by ?? []).some((b) => waiting.has(b))) { waiting.add(x.id); grew = true; }
    }
    if (targets.length === 1) for (const b of targets[0].blocked_by ?? []) waiting.add(b);
    return waiting;
  }, [tasks, key]); // eslint-disable-line react-hooks/exhaustive-deps
  const byId = useMemo(() => new Map(tasks.map((x) => [x.id, x])), [tasks]);
  const fr = useFrecency();
  const options = useMemo(() => !targets.length ? [] : rank(tasks.filter((x) => !x.archived && !x.chat && x.status === "open" && !banned.has(x.id)), q,
    (o) => `${o.title} ${o.id} ${o.parent ? byId.get(o.parent)?.title ?? "" : ""}`, (o) => frecency(`task:${o.id}`), q.trim() ? 60 : 40),
    [key, tasks, banned, byId, q, fr]); // eslint-disable-line react-hooks/exhaustive-deps
  const choose = (b: Task) => {
    bump(`task:${b.id}`);
    const apply = (ts: Task[], st: Store) => { for (const t of ts) if (t.status === "open" && t.id !== b.id && !(t.blocked_by ?? []).includes(b.id)) void st.edit(t.id, { add_blocked_by: [b.id] }); };
    apply(targets, store);
    remember("block", (x, st) => apply(tasksOf(st, x), st));
    close();
  };
  return (
    <Command.List className={listCls}>
      <Empty>No open task matches.</Empty>
      {options.map((o) => {
        const parent = o.parent ? byId.get(o.parent) : undefined;
        return (
          <Command.Item key={o.id} value={`${o.title} ${o.id} ${parent?.title ?? ""}`} onSelect={() => choose(o)} className={optionCls} data-testid="blocker-option">
            <Lock /><span className="min-w-0 flex-1 truncate">{o.title}</span>
            <span className="max-w-[40%] truncate text-[12.5px] text-fg-3">{parent ? parent.title : listName(o.list)}</span>
          </Command.Item>
        );
      })}
    </Command.List>
  );
}

// --- Due date… ---------------------------------------------------------------------------------------

/** Set the due day (a time typed with it, or the task's own time kept) of each task; the server moves the hiding
 *  with the date (ops.edit) and the optimistic patch applies the same rule. */
function setDue(st: Store, targets: Task[], d: string | null, keepTime: boolean): void {
  const today = dayOf(st.now);
  for (const t of targets) {
    const due = d && keepTime && !d.includes("T") && t.due?.includes("T") ? `${d}${t.due.slice(10, 16)}` : d;
    const hide = hidingAfterMove(t.hide_until, t.due, due, today);
    void st.edit(t.id, { due }, hide !== t.hide_until ? { due, hide_until: hide } : { due });
  }
}

/** A day, read from what is typed ("fri" offers this Friday and the next), or one of the usual ones; the date and
 *  time fields below for anything else. Setting a day keeps a task's time unless a time was typed. */
function DuePick({ pick, q, close }: PickProps) {
  const ui = useUI();
  const store = useStore();
  const { now } = store;
  const targets = useTargets(pick);
  const one = targets.length === 1 ? targets[0] : null;
  const today = dayOf(now);
  const [day, setDay] = useState(one?.due ? dayOf(one.due) : "");
  const [time, setTime] = useState(one?.due?.includes("T") ? one.due.slice(11, 16) : "");
  const dow = parse(today).getDay();
  const typed = q.trim() ? pickDays(q, today) : [];
  const quick = q.trim() ? [] : [
    { label: "Today", d: today },
    { label: "Tomorrow", d: addDays(today, 1) },
    { label: "Saturday", d: addDays(today, ((6 - dow + 7) % 7) || 7) },
    { label: "Next week", d: addDays(today, ((1 - dow + 7) % 7) || 7) },
    { label: "In 2 weeks", d: addDays(today, 14) },
  ];
  const save = (d: string | null, keepTime = true) => {
    setDue(store, targets, d, keepTime);
    remember("due", (x, st) => setDue(st, tasksOf(st, x), d, keepTime));
    close();
  };
  const label = (d: string) => <>{weekday(d)} {shortDate(d, now)}{d.includes("T") && <span className="ml-1.5 text-fg-3">{clock(d)}</span>}</>;
  const cur = one?.due ?? null;
  const repeatOk = targets.some((t) => !t.chat) && (!q.trim() || fuzzyScore(q, "repeat every") > 0);
  return <>
    <Command.List className={listCls}>
      {q.trim() && !typed.length && !repeatOk && <div className="px-3 py-6 text-center text-[14px] text-fg-3">Not a day. Try fri, tomorrow 5pm, nov 20 or 3d.</div>}
      {typed.map((d) => (
        <Command.Item key={d} value={`day ${d}`} onSelect={() => save(d)} className={optionCls} data-testid="due-option">
          <CalendarDays /><span className="min-w-0 flex-1 truncate">{label(d)}</span>
        </Command.Item>
      ))}
      {quick.map((x) => (
        <Command.Item key={x.label} value={`quick ${x.label}`} onSelect={() => save(x.d)} className={optionCls} data-testid="due-option">
          <CalendarDays /><span className="min-w-0 flex-1 truncate">{x.label}</span>
          <span className="text-[12.5px] text-fg-3">{weekday(x.d)} {shortDate(x.d, now)}</span>
          {cur && dayOf(cur) === x.d && <Check className="!text-accent" />}
        </Command.Item>
      ))}
      {!q.trim() && targets.some((t) => t.due) && (
        <Command.Item value="no date" onSelect={() => save(null)} className={optionCls}><X /><span className="flex-1">No date</span></Command.Item>
      )}
      {repeatOk && (
        <Command.Item value="repeat" onSelect={() => ui.setPick({ verb: "repeat", ids: pick.ids })} className={optionCls}>
          <Repeat2 /><span className="flex-1">{verb("repeat").name}</span>
        </Command.Item>
      )}
    </Command.List>
    <div className="flex shrink-0 items-center gap-2 border-t border-line px-3 py-2.5">
      <input type="date" aria-label={verb("due").help!.label} value={day} onChange={(e) => setDay(e.target.value)} onKeyDown={(e) => e.stopPropagation()} className={cn(field, "flex-1")} />
      <input type="time" aria-label="Time" value={time} onChange={(e) => setTime(e.target.value)} onKeyDown={(e) => e.stopPropagation()} className={cn(field, "w-[118px]")} />
      <button type="button" disabled={!day} onClick={() => save(time ? `${day}T${time}` : day, false)}
        className="inline-flex h-10 items-center gap-1.5 rounded-lg bg-accent px-3 text-[14px] font-semibold text-accent-ink disabled:bg-well disabled:text-fg-4"><Check className="size-4" />Set</button>
    </div>
  </>;
}

// --- Tags… ---------------------------------------------------------------------------------------

/** Type tags (comma or space) and Enter adds them; the tags they have are listed with a tick (choosing one takes
 *  it off), then the other known tags. Stays open for more; Esc leaves. */
function TagsPick({ pick, q, setQ }: PickProps) {
  const store = useStore();
  const { tasks } = store;
  const targets = useTargets(pick);
  const shown = (t: string) => !t.startsWith("model:");
  const onAll = (tag: string) => targets.length > 0 && targets.every((t) => t.tags.includes(tag));
  const have = [...new Set(targets.flatMap((t) => t.tags))].filter(shown).sort();
  const known = useMemo(() => [...new Set(tasks.filter((t) => !t.archived).flatMap((t) => t.tags))].filter(shown).sort(), [tasks]);
  const words = q.split(/[,\s]+/).map((s) => s.replace(/^#/, "").trim().toLowerCase()).filter(Boolean);
  const set = (f: (tags: string[]) => string[]) => {
    const apply = (ts: Task[], st: Store) => {
      for (const t of ts) {
        const next = [...new Set(f(t.tags))].sort();
        if (next.join() !== [...t.tags].sort().join()) void st.edit(t.id, { tags: next }, { tags: next });
      }
    };
    apply(targets, store);
    remember("tags", (x, st) => apply(tasksOf(st, x), st));
  };
  const add = (ws: string[]) => { if (ws.length) set((tags) => [...tags, ...ws]); setQ(""); };
  const match = (tag: string) => !q.trim() || words.some((w) => fuzzyScore(w, tag) > 0);
  return (
    <Command.List className={listCls}>
      {words.length > 0 && !words.every(onAll) && (
        <Command.Item value="add" onSelect={() => add(words)} className={optionCls} data-testid="tags-add">
          <Plus /><span className="min-w-0 flex-1 truncate">Add {words.map((w) => `#${w}`).join(" ")}</span><Kbd>↵</Kbd>
        </Command.Item>
      )}
      {have.filter(match).map((tag) => (
        <Command.Item key={`on ${tag}`} value={`on ${tag}`} onSelect={() => set((tags) => tags.filter((x) => x !== tag))} className={optionCls} data-testid="tags-on">
          <Hash /><span className="min-w-0 flex-1 truncate">#{tag}</span>
          <span className="text-[12px] text-fg-3">{onAll(tag) ? "take off" : "on some"}</span><Check className="!text-accent" />
        </Command.Item>
      ))}
      {known.filter((t) => !have.includes(t) && match(t)).slice(0, 30).map((tag) => (
        <Command.Item key={`k ${tag}`} value={`known ${tag}`} onSelect={() => add([tag])} className={optionCls}>
          <Hash /><span className="min-w-0 flex-1 truncate text-fg-3">#{tag}</span>
        </Command.Item>
      ))}
      {!have.length && !q.trim() && <div className="px-3 py-3 text-[14px] text-fg-3">No tags yet.</div>}
    </Command.List>
  );
}

// --- List… ---------------------------------------------------------------------------------------

function ListPick({ pick, q, close }: PickProps) {
  const store = useStore();
  const lists = useMemo(() => movableLists(store.lists, store.folders), [store.lists, store.folders]);
  const targets = useTargets(pick).filter((t) => !t.parent);   // a subtask lives in its parent's list
  const one = targets.length === 1 ? targets[0] : null;
  const shown = rank(lists, q, (l) => l.name, (l) => frecency(`list:${l.id}`));
  const fresh = q.trim().toLowerCase();
  const set = (id: string) => {
    bump(`list:${id}`);
    const apply = (ts: Task[], st: Store) => { for (const t of ts) if (!t.parent && (t.list || INBOX) !== id) void st.edit(t.id, { list: listValue(id) }, { list: listValue(id) }); };
    apply(targets, store);
    remember("list", (x, st) => apply(tasksOf(st, x), st));
    close();
  };
  return (
    <Command.List className={listCls}>
      {shown.map((l) => {
        const Icon = l.folder ? FolderGit2 : listIcon(l.id);
        return (
          <Command.Item key={l.id} value={`list ${l.id}`} onSelect={() => set(l.id)} className={optionCls} data-folder={l.folder ?? undefined}>
            <Icon /><span className="min-w-0 flex-1 truncate">{l.name}</span>
            {l.folder && <span className="max-w-[40%] truncate text-[12.5px] text-fg-3">{folderLabel(l.folder)}</span>}
            {one && shownListId(one, store.folders) === l.id && <Check className="!text-accent" />}
          </Command.Item>
        );
      })}
      {fresh && !lists.some((l) => l.id === fresh || l.name.toLowerCase() === fresh) && (
        <Command.Item value="list new" onSelect={() => set(fresh === "inbox" ? INBOX : fresh)} className={optionCls}>
          <Plus /><span className="min-w-0 flex-1 truncate">New list “{listName(fresh)}”</span>
        </Command.Item>
      )}
    </Command.List>
  );
}

// --- Priority… -----------------------------------------------------------------------------------

const PRIORITY_HINT: Record<string, string> = { high: "Shown first, in Today's Important section", low: "Dimmed; the little things" };

/** The three priorities; 1, 2 or 3 picks one (the line passes the digit when nothing is typed). */
function PriorityPick({ pick, close }: PickProps) {
  const { setPriority } = useStore();
  const targets = useTargets(pick);
  const cur = targets.length && targets.every((t) => t.priority === targets[0].priority) ? targets[0].priority : undefined;
  return (
    <Command.List className={listCls}>
      {PRIORITIES.map((p, i) => (
        <Command.Item key={p.name} value={`priority ${i + 1} ${p.name}`} data-priority={p.value ?? "none"} onSelect={() => { setPriority(targets.map((t) => t.id), p.value); remember("priority", (x, st) => st.setPriority(x, p.value)); close(); }} className={optionCls}>
          <span className="w-4 shrink-0 text-center text-[12px] text-fg-3 tnum">{i + 1}</span>
          <span className="min-w-0 flex-1">
            <span className={cn("block", p.value === "high" && "font-semibold text-fg", p.value === "low" && "text-fg-3")}>{p.value === "high" && <b className="mr-1">!</b>}{p.name}</span>
            {PRIORITY_HINT[p.value ?? ""] && <span className="block text-[12.5px] leading-[17px] text-fg-3">{PRIORITY_HINT[p.value ?? ""]}</span>}
          </span>
          {cur === p.value && <Check className="!text-accent" />}
        </Command.Item>
      ))}
    </Command.List>
  );
}

/** A digit typed into an empty Priority… line: the priority it picks. */
export const priorityDigit = (key: string) => (["1", "2", "3"].includes(key) ? PRIORITIES[Number(key) - 1] : null);

// --- Folder… (a Claude job's folder) and Project… (a new chat's) -----------------------------------------

/** Type part of a project's name or path ("mtd", "hous auto") and the best match is on top; nothing typed puts the
 *  folders used most and lately first. For a task's folder any typed path can be used as well. */
function ProjectPick({ pick, q, close }: PickProps) {
  const { edit } = useStore();
  const targets = useTargets(pick);
  const ranked = useRankedProjects(q);
  const typed = q.trim();
  const free = pick.verb === "folder";
  const value = pick.project ? pick.project.value : targets.length === 1 ? targets[0].assignee_cwd ?? null : null;
  const none = pick.project?.none ?? (targets.length === 1 && targets[0].parent ? "No folder: a fresh work folder" : "No folder: Claude picks one");
  const choose = (path: string | null) => {
    pickedProject(path);
    if (pick.project) pick.project.onPick(path);
    else for (const t of targets) if ((t.assignee_cwd ?? null) !== path) void edit(t.id, { assignee_cwd: path });
    close();
  };
  const pathLike = /^[~/.]/.test(typed) || typed.includes("/");
  const useTyped = free && typed && !ranked.some((p) => p.path === typed) && (
    <Command.Item value={`typed ${typed}`} onSelect={() => choose(typed)} className={optionCls} data-testid="project-typed">
      <TextCursorInput /><span className="min-w-0 flex-1 truncate font-mono text-[13px]">Use “{typed}”</span>
    </Command.Item>
  );
  return (
    <Command.List className={listCls}>
      {!typed && (
        <Command.Item value="none" onSelect={() => choose(null)} className={optionCls} data-testid="project-none">
          <Sparkle /><span className="min-w-0 flex-1 truncate">{none}</span>{!value && <Check className="!text-accent" />}
        </Command.Item>
      )}
      {pathLike && useTyped}
      {ranked.map((p) => (
        <Command.Item key={p.key} value={`project ${p.key}`} onSelect={() => choose(p.path)} className={optionCls} data-testid="project-option">
          <FolderGit2 />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-fg">{p.name}</span>
            <span className="block truncate text-[12px] text-fg-3">{p.rel || p.path}</span>
          </span>
          {value === p.path && <Check className="!text-accent" />}
        </Command.Item>
      ))}
      {!pathLike && useTyped}
      {!ranked.length && !free && <div className="px-3 py-6 text-center text-[14px] text-fg-3">No project matches.</div>}
    </Command.List>
  );
}

// --- Save view… (a command with no object: the open list's find, under a name) --------------------------

function SaveViewPick({ q, close }: PickProps) {
  const ui = useUI();
  const { saveView } = useStore();
  const query = (ui.route.params.get("q") ?? "").trim();
  const name = q.trim();
  return (
    <Command.List className={listCls}>
      {name ? (
        <Command.Item value="save" onSelect={async () => { if (await saveView(name, { query, pinned: true })) { setParam("view", name, true); close(); } }} className={optionCls} data-testid="saveview-save">
          <Bookmark /><span className="min-w-0 flex-1 truncate">Save “{name}”{query && <span className="ml-1.5 text-fg-3">{query}</span>}</span><Kbd>↵</Kbd>
        </Command.Item>
      ) : <div className="px-3 py-6 text-center text-[14px] text-fg-3">Type a name. The view keeps {query ? <>“{query}”</> : "this list"} and is pinned.</div>}
    </Command.List>
  );
}

// --- Repeat… ---------------------------------------------------------------------------------------

const UNIT_WORDS: Record<string, string> = { d: "d", day: "d", days: "d", w: "w", wk: "w", wks: "w", week: "w", weeks: "w", m: "m", mo: "m", month: "m", months: "m", y: "y", yr: "y", year: "y", years: "y" };
const NAMED: Record<string, string> = { daily: "1d", weekly: "1w", fortnightly: "2w", biweekly: "2w", monthly: "1m", yearly: "1y", annually: "1y" };

/** "3w", "3 weeks", "every 10 days", "monthly": the interval, or null. */
export function parseEvery(text: string): string | null {
  const t = text.trim().toLowerCase().replace(/^every\s+/, "");
  if (NAMED[t]) return NAMED[t];
  const m = /^(\d{1,3})?\s*([a-z]+)$/.exec(t);
  const u = m && UNIT_WORDS[m[2]];
  const n = m ? Number(m[1] ?? "1") : 0;
  return u && n >= 1 ? `${n}${u}` : null;
}

/** An interval, typed or one of the usual ones, for every target; each keeps its own "counted from" (a new repeat
 *  is counted from completion, the brief's rule). "More options…" opens the full editor on the task's page. */
function RepeatPick({ pick, q, close }: PickProps) {
  const ui = useUI();
  const store = useStore();
  const targets = useTargets(pick).filter((t) => !t.chat);
  const one = targets.length === 1 ? targets[0] : null;
  const typed = q.trim() ? parseEvery(q) : null;
  const usual = ["1d", "1w", "2w", "3w", "1m", "3m", "1y"].filter((e) => !q.trim() || fuzzyScore(q, repeatLabel(e)) > 0);
  const choices = typed ? [typed, ...usual.filter((e) => e !== typed)] : usual;
  const apply = (ts: Task[], st: Store, every: string | null) => {
    for (const t of ts) {
      if (every === null) { if (t.repeat) void st.edit(t.id, { every: null }, { repeat: null }); continue; }
      const from = t.repeat?.from ?? "completion";
      if (t.repeat?.every !== every) void st.edit(t.id, { every, from }, { repeat: { every, from } });
    }
  };
  const set = (every: string | null) => {
    apply(targets, store, every);
    remember("repeat", (x, st) => apply(tasksOf(st, x).filter((t) => !t.chat), st, every));
    close();
  };
  return (
    <Command.List className={listCls}>
      {!choices.length && <div className="px-3 py-6 text-center text-[14px] text-fg-3">Not an interval. Try 3w, 10d or monthly.</div>}
      {choices.map((e) => (
        <Command.Item key={e} value={`every ${e}`} onSelect={() => set(e)} className={optionCls} data-testid="repeat-option">
          <Repeat2 /><span className="min-w-0 flex-1 truncate first-letter:uppercase">{repeatLabel(e)}</span>
          {one?.repeat?.every === e && <Check className="!text-accent" />}
        </Command.Item>
      ))}
      {!q.trim() && targets.some((t) => t.repeat) && (
        <Command.Item value="no repeat" onSelect={() => set(null)} className={optionCls}><X /><span className="flex-1">Don't repeat</span></Command.Item>
      )}
      {one && !q.trim() && (
        <Command.Item value="more options" onSelect={() => { close(); if (ui.route.task !== one.id) ui.open(one.id); ui.requestEdit(one.id, "repeat"); }} className={optionCls}>
          <Repeat2 /><span className="flex-1 text-fg-3">More options (counted from the due date)…</span>
        </Command.Item>
      )}
    </Command.List>
  );
}

// --- Reply, Add a subtask, Rename: the line takes text ----------------------------------------------

/** One row that sends what is typed; Enter picks it. */
function TextAction({ q, icon, label, onSend, testid }: { q: string; icon: ReactNode; label: string; onSend: () => void; testid: string }) {
  return (
    <Command.List className={listCls}>
      {q.trim()
        ? <Command.Item value="send" onSelect={onSend} className={optionCls} data-testid={testid}>{icon}<span className="min-w-0 flex-1 truncate">{label}</span><Kbd>↵</Kbd></Command.Item>
        : <div className="px-3 py-6 text-center text-[14px] text-fg-3">Type, then Enter.</div>}
    </Command.List>
  );
}

/** Reply to Claude on each target (a Claude task or a chat): it cannot be unsent, so `.` does not repeat it. */
function ReplyPick({ pick, q, close }: PickProps) {
  const { reply } = useStore();
  const targets = useTargets(pick);
  return <TextAction q={q} icon={<MessageSquareReply />} testid="reply-send" label={targets.length > 1 ? `Send to ${targets.length} tasks` : "Send"}
    onSend={() => { for (const t of targets) void reply(t.id, q.trim()); close(); }} />;
}

/** A subtask under each target; the line stays open for the next one. */
function SubtaskPick({ pick, q, setQ }: PickProps) {
  const { addSubtask } = useStore();
  const targets = useTargets(pick);
  return <TextAction q={q} icon={<ListPlus />} testid="subtask-add" label={`Add “${q.trim()}”`}
    onSend={() => {
      const title = q.trim();
      for (const t of targets) addSubtask(t.id, title);
      remember("subtask", (x, st) => x.forEach((id) => st.addSubtask(id, title)));
      setQ("");
    }} />;
}

/** A new title for one task (the line opens holding the old one). */
function RenamePick({ pick, q, close }: PickProps) {
  const { edit } = useStore();
  const t = useTargets(pick)[0];
  return <TextAction q={q} icon={<PenLine />} testid="rename-save" label={`Rename to “${q.trim()}”`}
    onSend={() => { const title = q.trim(); if (t && title !== t.title) void edit(t.id, { title }, { title }); close(); }} />;
}
