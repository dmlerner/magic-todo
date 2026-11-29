import {
  Archive, Bug, CalendarDays, Check, ChevronRight, Cpu, Eye, EyeOff, Trash2, Flag, FolderOpen, Hash, History, ListTree, Lock, MessageCircle, Moon, MoreHorizontal, Plus, Repeat2, RotateCcw, Sparkle, StickyNote, Undo2, X,
} from "lucide-react";
import { forwardRef, useEffect, useMemo, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { useTabTitle } from "@/lib/use-tab-title";
import { ITEM } from "@/lib/tabtitle";
import { useStore } from "@/data/store";
import { chatProjectOf, folderLabel, listName, shownListId } from "@/data/lists";
import { ancestors, blockedBy, blocking, cap, isHidden, isUnread, modelTag, hidesChores, hidesSubtasks, NEEDS_ALEX, progress, runFor, todayGroups } from "@/data/selectors";
import type { Completion, Run, Step, Task } from "@/data/types";
import { ArtifactList, FileList, shortPath } from "@/components/Activity";
import { Attachments } from "@/components/Attachments";
import { ClaudeMark, DueBadge, Pill, RunPill } from "@/components/badges";
import { Checklist } from "@/components/Checklist";
import { ModelEditor, NotesEditor, Picker, priorityLabel, RepeatEditor, TitleEditor } from "@/components/Editors";
import { InDoc, MarkdownViewer, useProjectBase } from "@/components/MarkdownViewer";
import { FilesReplyBox, useChatFiles } from "@/components/ChatAttach";
import { QuoteChip, rememberChatMode, storedChatMode, TaskChats, useTaskChat, type TaskChat } from "@/components/TaskChats";
import { useChatInPlace } from "@/components/ChatAbout";
import { refPath, runOwner, RUN_PARAM } from "@/lib/pane";
import { TimeSection } from "@/components/Timing";
import { listIcon } from "@/components/Nav";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from "@/components/ui/menu";
import { addInterval, ago, clock, daysBetween, dayOf, dueInfo, intervalDays, whenLabel, nextDue, repeatLabel, repeatShort, shortDate } from "@/lib/dates";
import { cn } from "@/lib/utils";
import { chatComposer, chatHint, chatModeAtOpen, composerFor } from "@/lib/composer";
import { useUI, type PickVerb } from "@/ui-state";
import { KEY_SUMMARY } from "@/keymap";
import { FindCtx, useItemFindPage } from "@/components/ItemFind";
import { ResultCard, Said, Thread, chatItems, jobItems, noteEntries } from "@/components/Thread";
import { brief } from "@/lib/brief";
import { askedLine, summary } from "@/lib/summary";
import { DetailsFold, SummaryCard, detailsHint } from "@/components/Summary";
import { plainHeadline } from "@/lib/headline";
import { PaneItems } from "@/components/PaneMenu";
import { afterPaint, DetailBar, Frame, isPage, Section, useOpenAt } from "@/components/Frame";
import { ONLY, useInfoOnly } from "@/components/SidePanel";
import { setParam } from "@/lib/router";
import { useRunClock } from "./Claude";
import { StopControl } from "@/components/StopControl";
import { useChatLeave } from "./ChatPage";
import { erasedText, isIncognito, KEEP_CHOICES, keepOf, parseKeep } from "@/data/incognito";

const norm = (x: string) => x.replace(/\s+/g, " ").trim();
/** A long capture: the notes are exactly what was said and the title is its beginning. Then the
 *  text is shown once, as the title block, and there is no Notes card (MTD-45b7fi). */
export function capturedOnce(t: Task): boolean {
  const c = t.capture;
  if (!c?.text || norm(t.notes) !== norm(c.text) || t.notes.trim() === "") return false;
  const head = norm(t.title).replace(/…$/, "").trimEnd();
  return norm(c.text).startsWith(head);
}

const SOURCE: Record<string, string> = { keep: "Keep", ha: "Voice", nl: "Voice", web: "App", android: "Phone app", watch: "Watch", cli: "CLI", claude: "Claude", test: "Test" };

function Rhythm({ task, mine }: { task: Task; mine: Completion[] }) {
  const { now } = useStore();
  if (!task.repeat || mine.length < 2) return null;
  const target = intervalDays(task.repeat.every);
  const gaps = mine.slice(1).map((c, i) => ({ c, days: daysBetween(mine[i].on, c.on) }));
  const sinceLast = { days: daysBetween(mine[mine.length - 1].on, now), open: true };
  const all = [...gaps.map((g) => ({ days: g.days, label: `${shortDate(g.c.on)}: ${g.days} days after the one before`, open: false })), { ...sinceLast, label: `${sinceLast.days} days so far` }];
  const max = Math.max(target * 1.6, ...all.map((a) => a.days));
  const avg = Math.round(gaps.reduce((n, g) => n + g.days, 0) / gaps.length);
  const H = 64;
  return (
    <div className="rounded-xl border border-line bg-raised p-4">
      <div className="flex items-baseline justify-between gap-3">
        <div className="text-[14px] text-fg-2">Days between completions</div>
        <div className="text-[12.5px] text-fg-3 tnum">average <span className="text-fg">{avg}</span> <span className="ml-1.5">target {Math.round(target)}</span></div>
      </div>
      <div className="relative mt-3" style={{ height: H }}>
        <div className="absolute inset-x-0 border-t border-dashed border-fg-4" style={{ bottom: (target / max) * H }} aria-hidden>
          <span className="absolute -top-[9px] right-0 bg-raised pl-1.5 text-[11px] text-fg-3 tnum">{Math.round(target)}d</span>
        </div>
        <div className="absolute inset-0 flex items-end gap-[2px] pr-8">
          {all.map((a, i) => (
            <div key={i} className="group relative flex h-full flex-1 items-end justify-center" title={a.label}>
              <div
                className={cn("w-full max-w-[22px] rounded-t-[4px]", a.open ? "bg-late/70 [background-image:repeating-linear-gradient(135deg,transparent_0_3px,rgba(0,0,0,0.35)_3px_5px)]" : a.days > target + 2 ? "bg-fg-3" : "bg-fg-4")}
                style={{ height: Math.max(3, (a.days / max) * H) }}
              />
              <span className="pointer-events-none absolute -top-6 hidden whitespace-nowrap rounded-md border border-line-strong bg-overlay px-1.5 py-0.5 text-[11px] text-fg-2 group-hover:block tnum">{a.label}</span>
            </div>
          ))}
        </div>
      </div>
      <div className="mt-2 flex justify-between text-[11px] text-fg-3 tnum"><span>{shortDate(mine[1].on)}</span><span className="pr-8">now</span></div>
    </div>
  );
}

/** Completions, newest first. For a task counted from completion, lateness is measured against
 *  the interval after the completion before it (that is when it was due). */
function HistoryList({ task, mine }: { task: Task; mine: Completion[] }) {
  const { undoDone, readOnly } = useStore();
  if (!mine.length) return <div className="rounded-xl border border-dashed border-line-strong px-4 py-4 text-[14px] text-fg-3">Not done yet. {task.repeat?.from === "completion" ? "The clock starts the first time it is." : ""}</div>;
  const rows = mine.map((c, i) => {
    const prev = mine[i - 1];
    const late = task.repeat?.from === "completion" && prev ? daysBetween(addInterval(prev.on, task.repeat.every), c.on) : null;
    return { c, late };
  }).reverse();
  return (
    <div className="border-y border-line [&>*+*]:border-t [&>*+*]:border-line" data-testid="history">
      {rows.slice(0, 8).map(({ c, late }, i) => (
        <div key={c.event} className="flex h-11 items-center gap-3 px-4 text-[14px]">
          <Check className="size-4 text-accent/80" strokeWidth={2.5} />
          <span className="w-[92px] text-fg tnum">{shortDate(c.on)}</span>
          <span className={cn("flex-1 tnum", "text-fg-3")}>
            {late === null ? (i === rows.length - 1 ? "first" : "") : late > 0 ? `${late} ${late === 1 ? "day" : "days"} late` : late < 0 ? `${-late} early` : "on time"}
          </span>
          <span className="text-[12.5px] text-fg-3">{SOURCE[c.source] ?? c.source}</span>
          {i === 0 && !readOnly && (
            <button type="button" onClick={() => undoDone(task.id)} className="-mr-2 inline-flex h-8 items-center gap-1 rounded-md px-2 text-[12.5px] text-fg-3 hover:bg-white/[0.06] hover:text-fg pointer-coarse:h-10">
              <Undo2 className="size-3.5" />Undo last completion
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

/** Blocked by (each removable, Add blocker) and Blocking (read-only), as compact rows. Not shown
 *  when there is nothing in either. */
function Blockers({ task }: { task: Task }) {
  const { tasks, edit, readOnly } = useStore();
  const ui = useUI();
  const byId = new Map(tasks.map((x) => [x.id, x]));
  const own = task.blocked_by ?? [];
  const blocks = blocking(tasks, task);
  const via = blockedBy(tasks, task);
  const add = !readOnly && task.status === "open" && (
    <button type="button" data-write data-testid="add-blocker" onClick={() => ui.setBlockerFor(task.id)} className="inline-flex h-9 items-center gap-1.5 self-start rounded-lg px-2 text-[13.5px] text-fg-3 hover:bg-white/[0.05] hover:text-fg">
      <Plus className="size-4" />Add blocker
    </button>
  );
  const open = (id: string) => ui.open(id);
  // Nothing to show: nothing at all (the "…" menu and the palette have "Blocked by…"), so the chips stay high.
  if (!own.length && !blocks.length && !(via.blockers.length > 0 && via.via.id !== task.id)) return null;
  return (
    <div className="grid grid-cols-1 gap-4" data-testid="blockers">
      <Section title="Blocked by" right={own.length > 0 && add ? add : undefined}>
        {own.length > 0 ? (
          <div className="border-y border-line [&>*+*]:border-t [&>*+*]:border-line">
            {own.map((id) => {
              const b = byId.get(id);
              const live = !!b && b.status === "open" && !b.archived;
              return (
                <div key={id} className="flex min-h-11 items-center gap-2 pl-3 pr-1" data-testid="blocker" data-open={live || undefined}>
                  <Lock className={cn("size-4 shrink-0", live ? "text-fg-2" : "text-fg-4")} />
                  {b ? (
                    <button type="button" onClick={() => open(id)} className={cn("min-w-0 flex-1 truncate py-2 text-left text-[14.5px]", live ? "text-fg" : "text-fg-3 line-through")}>{b.title}</button>
                  ) : <span className="min-w-0 flex-1 truncate py-2 text-[14.5px] italic text-fg-4">Missing task</span>}
                  {!live && b && <span className="shrink-0 text-[12px] text-fg-3">{b.archived ? "archived" : "done"}</span>}
                  {!readOnly && <button type="button" data-write aria-label={`Remove blocker: ${b?.title ?? id}`} onClick={() => void edit(task.id, { remove_blocked_by: [id] })} className="grid size-9 shrink-0 place-items-center rounded-lg text-fg-3 hover:bg-white/[0.06] hover:text-fg"><X className="size-4" /></button>}
                </div>
              );
            })}
          </div>
        ) : add}
        {via.blockers.length > 0 && via.via.id !== task.id && (
          <p className="mt-2 px-1 text-[13px] text-fg-3">Held up through <button type="button" onClick={() => open(via.via.id)} className="text-fg-2 underline decoration-fg-4 underline-offset-2">{via.via.title}</button>, which waits on {via.blockers.map((b) => b.title).join(", ")}.</p>
        )}
      </Section>
      {blocks.length > 0 && (
        <Section title="Blocking" right={<span className="text-[13px] text-fg-3 tnum">{blocks.length}</span>}>
          <div className="border-y border-line [&>*+*]:border-t [&>*+*]:border-line">
            {blocks.map((b) => (
              <button key={b.id} type="button" data-testid="blocking" onClick={() => open(b.id)} className="flex min-h-11 w-full items-center gap-2 px-3 text-left text-[14.5px] text-fg hover:bg-white/[0.03]">
                <span className="min-w-0 flex-1 truncate">{b.title}</span><ChevronRight className="size-4 shrink-0 text-fg-4" />
              </button>
            ))}
          </div>
        </Section>
      )}
    </div>
  );
}

/** Where the task sits: its list, then every task above it, root first (each one opens it). A long
 *  chain folds its middle into "…" (a menu of the skipped ones), so the root and the parent are
 *  always one tap away (todo g9rx). */
function Crumbs({ task, chain, phone }: { task: Task; chain: Task[]; phone: boolean }) {
  const ui = useUI();
  const Icon = listIcon(chain[0]?.list ?? task.list);
  const fold = chain.length > (phone ? 2 : 3);
  const shown = fold ? [chain[0], null, chain[chain.length - 1]] : chain;
  const middle = fold ? chain.slice(1, -1) : [];
  const sep = <ChevronRight className="size-3.5 shrink-0 text-fg-4" />;
  const crumb = (t: Task, i: number) => (
    <button key={t.id} type="button" onClick={() => ui.open(t.id)} title={t.title} data-crumb={i === 0 ? "root" : i === shown.length - 1 ? "parent" : "mid"}
      className={cn("min-w-[2.5rem] truncate rounded px-0.5 hover:text-fg", i === shown.length - 1 ? "shrink" : "shrink-[3]")}>{t.title}</button>
  );
  return (
    <div className="flex min-w-0 flex-1 items-center gap-1 px-1 text-[13.5px] text-fg-3" data-testid="crumbs">
      <Icon className="size-4 shrink-0" />
      {(!phone || !chain.length) && <span className={cn("truncate", chain.length && "max-w-[9rem] shrink-0")}>{listName(chain[0]?.list ?? task.list)}</span>}
      {shown.map((t, i) => (
        <span key={t?.id ?? "fold"} className="contents">
          {(i > 0 || !phone || !chain.length) && sep}
          {t ? crumb(t, i) : (
            <Menu>
              <MenuTrigger asChild><button type="button" aria-label={`${middle.length} more`} className="shrink-0 rounded px-1 hover:text-fg">…</button></MenuTrigger>
              <MenuContent>
                {middle.map((m) => <MenuItem key={m.id} onSelect={() => ui.open(m.id)}><ListTree />{m.title}</MenuItem>)}
              </MenuContent>
            </Menu>
          )}
        </span>
      ))}
    </div>
  );
}

/** The bar over the item: where it was opened from and its place there (or its crumbs), previous and next,
 *  and the item's menu (components/Frame.tsx DetailBar). */
function TopBar({ task, onClose, phone, onFind, onChat }: { task: Task; onClose: () => void; phone: boolean; onFind?: () => void; onChat: () => void }) {
  const { task: get, edit, archive, readOnly } = useStore();
  const ui = useUI();
  const chain = useMemo(() => ancestors(task, get), [task, get]);
  const menu = (
    <Menu>
      <MenuTrigger asChild><Button variant="ghost" size="icon" aria-label="More" disabled={readOnly}><MoreHorizontal /></Button></MenuTrigger>
      <MenuContent>
        {!task.chat && <MenuItem onSelect={() => void edit(task.id, { assignee: task.assignee === "claude" ? null : "claude" })}>
          <Sparkle />{task.assignee === "claude" ? "Take back" : "Give to Claude"}
        </MenuItem>}
        {!task.chat && <MenuItem onSelect={onChat}><MessageCircle />Chat with Claude</MenuItem>}
        {!task.chat && <MenuItem onSelect={() => ui.setMoveFor(task.id)}><ListTree />Move to…</MenuItem>}
        {!task.chat && task.status === "open" && <MenuItem onSelect={() => ui.setBlockerFor(task.id)}><Lock />Blocked by…</MenuItem>}
        <PaneItems refv={{ kind: "task", id: task.id }} onHidden={() => { if (!ui.arm(task.id)) onClose(); }} />
        <MenuItem onSelect={() => ui.setReport(true)}><Bug />Report a bug…</MenuItem>
        {!(task.chat && isIncognito(task)) && <>
          <MenuSeparator />
          <MenuItem onSelect={() => { const armed = ui.arm(task.id); archive(task.id); if (!armed) onClose(); }}><Archive />{task.chat ? "Archive chat" : "Archive"}</MenuItem>
        </>}
      </MenuContent>
    </Menu>
  );
  return <DetailBar id={task.id} onClose={onClose} menu={menu} onFind={onFind} keepWhere={chain.length > 0} where={<Crumbs task={task} chain={chain} phone={phone} />} />;
}

/** One property as a pill (MTD-45b7fi; at every width since UI 8). Each opens its facet's editor. */
const Chip = forwardRef<HTMLButtonElement, ButtonHTMLAttributes<HTMLButtonElement> & { icon: React.ComponentType<{ className?: string }>; label: string; on?: boolean; dim?: boolean }>(
  ({ icon: Icon, label, on, dim, className, children, ...rest }, ref) => {
    const { readOnly } = useStore();
    return (
      <button ref={ref} type="button" disabled={readOnly} data-prop={label} data-chip {...rest}
        className={cn("inline-flex h-10 max-w-full items-center gap-1.5 rounded-full border px-3 text-[14px] transition-colors disabled:cursor-default",
          on ? "border-line-strong bg-well text-fg" : "border-line-strong bg-raised text-fg", dim && !on && "text-fg-3", className)}>
        <Icon className="size-[16px] shrink-0 opacity-80" /><span className="min-w-0 truncate">{children}</span>
      </button>
    );
  });

/** The facets that can be empty: an empty one has no chip of its own, it sits behind the `+` chip
 *  (docs/design-ground-up-ui.md 4.4, item 2). */
const FACETS = [
  { k: "due", label: "Due", icon: CalendarDays },
  { k: "repeat", label: "Repeat", icon: Repeat2 },
  { k: "priority", label: "Priority", icon: Flag },
  { k: "tags", label: "Tags", icon: Hash },
] as const;

/** The properties: one line of chips at every width (UI 8). A chip shows a facet's value and opens its
 *  picker, the same one its key opens (D, R, P, L, T, the palette). Empty facets and empty notes are
 *  behind one `+` chip; picking one draws its chip and opens it. Key the component by task id. */
function PropertyChips({ task, onNotes }: { task: Task; onNotes?: () => void }) {
  const { now, edit, readOnly, settings, folders } = useStore();
  const shownList = shownListId(task, folders);   // its list, else its folder's project (UI 20)
  const shownTags = task.tags.filter((t) => !t.startsWith("model:") && t !== NEEDS_ALEX);
  const [open, setOpen] = useState<string | null>(null);
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const on = (k: string) => ({ open: open === k, onOpenChange: (o: boolean) => setOpen(o ? k : null) });
  const close = () => setOpen(null);
  const ui = useUI();
  // Due, Priority, List, Tags and Folder are the line with a verb chip (UI 14, components/LinePicks.tsx); Repeat and Model
  // keep their popovers. Repeat waits a beat after the chip is drawn, so the popover anchors to it.
  const LINE: Record<string, PickVerb> = { due: "due", priority: "priority", list: "list", tags: "tags", cwd: "folder" };
  const pickOpen = (k: string) => !!ui.pick && ui.pick.verb === LINE[k] && ui.pick.ids.length === 1 && ui.pick.ids[0] === task.id;
  const openPick = (k: string) => ui.setPick({ verb: LINE[k], ids: [task.id] });
  const reveal = (k: string) => { setPicked((s) => new Set(s).add(k)); if (LINE[k]) openPick(k); else setTimeout(() => setOpen(k), 60); };
  useEffect(() => {
    const r = ui.editReq;
    if (!r || r.id !== task.id || !["due", "repeat", "list", "tags", "priority"].includes(r.field) || readOnly) return;
    ui.clearEdit();
    if (r.field === "list" && task.parent) return;
    reveal(r.field);
  }, [ui.editReq, task.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const empty: Record<(typeof FACETS)[number]["k"], boolean> = { due: !task.due, repeat: !task.repeat, priority: !task.priority, tags: !shownTags.length };
  const drawn = (k: keyof typeof empty) => !empty[k] || picked.has(k) || open === k || pickOpen(k);
  const behind = FACETS.filter((f) => !drawn(f.k));
  const claude = task.assignee === "claude";
  const repeatHint = task.repeat ? (task.repeat.from === "completion" ? "Counted from when it's done" : "On a fixed schedule") : undefined;
  const dueHint = task.due && task.completed && task.repeat ? `${task.repeat.from === "completion" ? "Set from" : "After"} last done ${shortDate(task.completed)}` : undefined;
  return (
    <div className="flex flex-wrap gap-x-2 gap-y-1.5" data-testid="chips">
      {drawn("due") && (
        <Chip icon={CalendarDays} label="Due" dim={!task.due} title={dueHint} onClick={() => openPick("due")}>
          {task.due ? <>{shortDate(task.due, now)}{task.due.includes("T") && `, ${clock(task.due)}`}{dueInfo(task, now).kind !== "later" && <DueBadge task={task} now={now} className="ml-1.5" />}</> : "No date"}
        </Chip>
      )}
      {drawn("repeat") && <Picker title="Repeat" {...on("repeat")} width={380} trigger={
        <Chip icon={Repeat2} label="Repeat" dim={!task.repeat} title={repeatHint} >
          {task.repeat ? repeatShort(task.repeat.every) : "Repeat"}
        </Chip>
      }><RepeatEditor task={task} close={close} /></Picker>}
      {drawn("priority") && (
        <Chip icon={Flag} label="Priority" dim={!task.priority} onClick={() => openPick("priority")} className={task.priority === "high" ? "font-semibold" : task.priority === "low" ? "text-fg-3" : undefined}>
          {task.priority === "high" && <b className="mr-0.5">!</b>}{priorityLabel(task.priority)}
        </Chip>
      )}
      {!task.parent && <Chip icon={listIcon(shownList)} label="List" onClick={() => openPick("list")}>{listName(shownList)}</Chip>}
      {drawn("tags") && (
        <Chip icon={Hash} label="Tags" dim={!shownTags.length} onClick={() => openPick("tags")}>{shownTags.length ? shownTags.map((t) => `#${t}`).join(" ") : "Tags"}</Chip>
      )}
      {/* who: never empty (Alex or Claude), so always a chip */}
      <Chip icon={Sparkle} label="Give to Claude" id={`claude-${task.id}`} on={claude} aria-pressed={claude} aria-label="Give to Claude" dim
        title={claude ? "Take back" : "Claude runs it and ticks it off"}
        onClick={() => !readOnly && void edit(task.id, { assignee: claude ? null : "claude" })}>{claude ? "Claude has it" : "Claude"}</Chip>
      {claude && (
        <Picker title="Model" {...on("model")} width={300} trigger={
          <Chip icon={Cpu} label="Model" dim title={modelTag(task) ? undefined : "Set on the Settings page"}>{modelTag(task) ? cap(modelTag(task)!) : `Default${settings?.settings.model ? ` (${cap(settings.settings.model)})` : ""}`}</Chip>
        }><ModelEditor task={task} close={close} /></Picker>
      )}
      {(claude || task.assignee_cwd) && (
        <Chip icon={FolderOpen} label="Folder" dim onClick={() => openPick("cwd")} title={task.assignee_cwd ?? (task.parent ? "A fresh work folder" : "Claude picks a project, or a fresh folder")}>{task.assignee_cwd ? shortPath(task.assignee_cwd) : "Folder"}</Chip>
      )}
      {!readOnly && (behind.length > 0 || onNotes) && (
        <Menu>
          <MenuTrigger asChild>
            <Chip icon={Plus} label="Add" data-testid="chip-add" aria-label="Add a property" title="Add a date, repeat, priority, tags or notes" className="w-10 justify-center px-0">{null}</Chip>
          </MenuTrigger>
          <MenuContent>
            {behind.map((f) => <MenuItem key={f.k} onSelect={() => reveal(f.k)}><f.icon />{f.label}</MenuItem>)}
            {onNotes && <MenuItem onSelect={onNotes}><StickyNote />Notes</MenuItem>}
          </MenuContent>
        </Menu>
      )}
    </div>
  );
}

const NOTE_ENTRY = /^\[\d{4}-\d\d-\d\d (Claude|Alex)\] /;

/** Notes split into Alex's words (what he wrote, and his "[date Alex]" replies) and Claude's
 *  "[date Claude]" entries: todo-dispatch copies every result and question into the notes, so
 *  on a job's page they repeat what is shown above (todo task 2yjh). */
export function splitNotes(notes: string): { mine: string; claude: string } {
  const mine: string[] = [], claude: string[] = [];
  let into = mine;
  for (const line of notes.split("\n")) {
    const m = line.match(NOTE_ENTRY);
    if (m) into = m[1] === "Claude" ? claude : mine;
    into.push(line);
  }
  return { mine: mine.join("\n").trim(), claude: claude.join("\n").trim() };
}

/** One of Claude's note entries: its gist as a line, opening to its brief (todo cyfk). Newest first above. */
function ClaudeNote({ text, about, date }: { text: string; about: string; date?: string }) {
  const { gist } = brief(text);
  const [open, setOpen] = useState(false);
  return (
    <div className="min-w-0" data-testid="claude-note">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="flex min-h-9 w-full min-w-0 items-center gap-1.5 text-left text-[14px] text-fg-2 hover:text-fg">
        <ChevronRight className={cn("size-3.5 shrink-0 text-fg-3 transition-transform", open && "rotate-90")} />
        <span className="min-w-0 flex-1 truncate">{gist || plainHeadline(text)}</span>
        <Said at={date} inline className="shrink-0" />
        <span className="shrink-0 text-[13px] text-fg-3">{open ? "less" : "more"}</span>
      </button>
      {open && <div className="mt-1"><ResultCard text={text} about={about} /></div>}
    </div>
  );
}

/** Notes: drawn only when there are any, or while they are being written (the `+` chip's Notes starts that). */
function Notes({ task, title = "Notes", foldClaude, editing, setEditing }: { task: Task; title?: string; foldClaude?: boolean; editing: boolean; setEditing: (v: boolean) => void }) {
  const { readOnly } = useStore();
  if (capturedOnce(task) && !editing) return null;
  const { mine, claude } = foldClaude ? splitNotes(task.notes) : { mine: task.notes, claude: "" };
  if (!editing && !mine.trim() && !claude) return null;
  const n = claude ? claude.split("\n").filter((l) => /^\[\d{4}-\d\d-\d\d Claude\] /.test(l)).length : 0;
  return (
    <Section title={title} right={!editing && !readOnly ? <button type="button" onClick={() => setEditing(true)} className="text-[13px] text-fg-3 hover:text-fg">Edit</button> : undefined}>
      {editing ? <NotesEditor task={task} onDone={() => setEditing(false)} />
        : mine ? <div className="rounded-xl border border-line bg-raised p-4" data-testid="notes" onDoubleClick={() => !readOnly && setEditing(true)}><MarkdownViewer title={`Notes: ${task.title}`}>{mine}</MarkdownViewer></div>
        : null}
      {!editing && claude && (
        <details className="group mt-2" data-testid="claude-notes">
          <summary className="flex min-h-10 cursor-pointer list-none items-center gap-1.5 text-[13.5px] text-fg-3 hover:text-fg">
            <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" />{n} {n === 1 ? "note" : "notes"} from Claude
          </summary>
          <div className="mt-2 grid gap-2" data-testid="claude-note-list">
            {noteEntries(claude).entries.filter((e) => e.who === "claude").reverse().map((e, i) => <ClaudeNote key={i} text={e.text} date={e.date} about={task.id} />)}
          </div>
        </details>
      )}
    </Section>
  );
}

/** What every item's frame shares: the title block on top (header), the created line at the bottom (history). */
type Shell = { head: ReactNode; foot: ReactNode; chats?: ReactNode };

/** The notes part's open/closed state, shared with the `+` chip's Notes. */
function useNotesEditing(task: Task) {
  const { readOnly } = useStore();
  const [editing, setEditing] = useState(false);
  const empty = !task.notes.trim();
  return { editing, setEditing, onNotes: empty && !readOnly ? () => setEditing(true) : undefined };
}

function Properties({ task, onNotes }: { task: Task; onNotes?: () => void }) {
  return (
    <>
      <PropertyChips key={task.id} task={task} onNotes={onNotes} />
      {!task.archived && <Blockers task={task} />}
    </>
  );
}

function ChoreFrame({ task, head, foot, chats }: { task: Task } & Shell) {
  const side = useSide(task);
  const { now, complete, undoDone, unsnooze, readOnly, completionsFor, artifactsFor } = useStore();
  const all = artifactsFor(task.id) ?? []; // from its subtasks' Claude runs, `todo artifact`, or attached
  const artifacts = all.filter((a) => !a.attached);
  const ui = useUI();
  const notes = useNotesEditing(task);
  const next = task.repeat ? nextDue(task, dayOf(now)) : null;
  const hidden = isHidden(task, now);
  const mine = completionsFor(task.id) ?? [];
  const done = task.status === "done";
  return <Frame frame="task" side={side} parts={{
    header: <>
      {head}
      {hidden && task.hide_until && (
        <div className="flex items-center gap-3 rounded-xl border border-line-strong bg-raised px-4 py-3" data-testid="resting">
          <Moon className="size-[18px] shrink-0 text-fg-3" />
          <div className="min-w-0 flex-1 text-[14px]">
            {task.repeat && task.due && task.hide_until === dayOf(task.due)
              ? <><span className="text-fg">Snoozed until {whenLabel(task.hide_until, now)}</span><span className="block text-[12.5px] text-fg-3">Done {task.completed ? ago(task.completed, now) : ""}; it comes back when it is next due.</span></>
              : <><span className="text-fg">Snoozed, back {whenLabel(task.hide_until, now)}</span><span className="block text-[12.5px] text-fg-3">Still due {task.due ? shortDate(task.due) : "whenever"}, so it comes back late.</span></>}
          </div>
          {!readOnly && <Button variant="secondary" size="sm" onClick={() => unsnooze(task.id)}>Unsnooze</Button>}
        </div>
      )}
      <div className="grid grid-cols-[1fr_auto] gap-2">
        {done ? (
          <Button variant="secondary" size="lg" className="w-full text-[16px]" data-write disabled={readOnly} onClick={() => undoDone(task.id)}><RotateCcw />Not done</Button>
        ) : (
          <Button variant="primary" size="lg" className="w-full text-[16px] font-semibold" data-write disabled={readOnly} onClick={() => { ui.arm(task.id); complete(task.id); }}>
            <Check strokeWidth={3} />Done{ui.layout !== "phone" && <Kbd hint className="ml-1 border-black/20 bg-black/10 text-accent-ink/70">X</Kbd>}
          </Button>
        )}
        <Button variant="secondary" size="lg" data-write disabled={readOnly || done} onClick={() => { ui.arm(task.id); ui.setSnoozeFor(task.id); }}><Moon />Snooze</Button>
        {next && !hidden && !done && (
          <p className="col-span-2 px-1 text-[13px] text-fg-3">
            Done today → next due <span className="text-fg-2">{whenLabel(next, now)}</span>{task.repeat!.from === "completion" ? <>, {repeatLabel(task.repeat!.every).replace("every ", "")} after today, however late this one is.</> : ", on its fixed schedule."}
          </p>
        )}
      </div>
    </>,
    properties: <Properties task={task} onNotes={notes.onNotes} />,
    notes: <Notes task={task} editing={notes.editing} setEditing={notes.setEditing} />,
    subtasks: <Checklist parent={task.id} />,
    conversation: task.assignee_result && (
      <Section title="Claude's result">
        <ResultCard text={task.assignee_result} about={task.id} />
      </Section>
    ),
    chats,
    files: <>
      <Attachments task={task} artifacts={all} />
      {artifacts.length > 0 && (
        <Section title="Deliverables" right={<span className="text-[13px] text-fg-3 tnum">{artifacts.length}</span>}>
          <ArtifactList artifacts={artifacts} task={task.id} />
        </Section>
      )}
    </>,
    history: <>
      <TimeSection task={task} isJob={false} />
      {(task.repeat || mine.length > 0) && (
        <Section title="History" right={task.repeat ? <span className="flex items-center gap-1.5 text-[13px] text-fg-3"><History className="size-3.5" />{task.repeat.from === "completion" ? "from completion" : "fixed"}</span> : undefined}>
          <div className="grid grid-cols-1 gap-3">
            <Rhythm task={task} mine={mine} />
            <HistoryList task={task} mine={mine} />
          </div>
        </Section>
      )}
      {foot}
    </>,
  }} />;
}

/** Which of the task's steps the feed shows: the latest run's, or all runs' (a repeating job
 *  has one run per cycle). */
function useJobSteps(task: Task, run: Run, all: boolean): { steps: Step[]; earlier: number } {
  const { activityFor } = useStore();
  const a = activityFor(task.id);
  return useMemo(() => {
    const steps = a?.steps ?? [];
    const key = run.run?.key;
    if (!key || all) return { steps, earlier: 0 };
    const mine = steps.filter((s) => s.run === key);
    return { steps: mine, earlier: new Set(steps.filter((s) => s.run !== key).map((s) => s.run)).size };
  }, [a?.steps, run.run?.key, all]);
}

/** Model, attempt, times and cost: in the side part with the time (todo tr0s; it was on the status line while
 *  Claude worked, todo task 2yjh). */
function RunMeta({ run }: { run: Run }) {
  const { now } = useStore();
  return (
    <>
      <span>{run.model}</span>
      {run.attempt > 1 && <span className="tnum">attempt {run.attempt}</span>}
      {run.started && <span className="tnum">started {ago(run.started, now)}</span>}
      {run.status === "done" && run.finished && <span className="tnum">finished {ago(run.finished, now)}</span>}
      {run.cost_usd != null && <span className="tnum" title="API-equivalent cost (the plan pays)">${run.cost_usd.toFixed(2)}</span>}
      {run.status === "stopped" && run.finished && <span className="tnum">stopped {ago(run.finished, now)}</span>}
    </>
  );
}

function RunFolder({ run }: { run: Run }) {
  const { notify } = useStore();
  const cwd = run.run?.cwd;
  if (!cwd || run.status === "queued") return null;
  const copy = () => navigator.clipboard?.writeText(cwd).then(() => notify({ tone: "info", title: "Folder path copied", detail: cwd }), () => notify({ tone: "info", title: "Folder", detail: cwd }));
  return (
    <button type="button" onClick={copy} title={`${cwd} (copy)`} className="inline-flex min-h-8 max-w-full items-center gap-2 self-start rounded-md text-left text-[13px] text-fg-3 hover:text-fg pointer-coarse:min-h-10">
      <FolderOpen className="size-4 shrink-0" /><span className="truncate font-mono text-[12.5px]">{shortPath(cwd)}</span>
    </button>
  );
}

/** The status line: the pill, why it waits, Stop; `brief` (Claude has stopped working) adds when. Model, cost and
 *  folder are in the side part with the time (todo tr0s), not in the conversation. */
import { deviceWait } from "@/lib/devices";

function JobStatus({ run, brief }: { run: Run; brief?: boolean }) {
  const { now, settings } = useStore();
  const clock = useRunClock(run);
  // why it has not started (settings.waiting: same folder, session limit, quota pace, ...)
  const why = run.status === "queued" && !run.starts ? settings?.waiting?.[run.task]?.replace(/^Your reply · /, "") : undefined;
  const label = run.status === "running" ? clock
    : run.status === "queued" ? (run.reply ? "Your reply" : run.retrying ? `Trying again, attempt ${run.attempt + 1}` : deviceWait(why) ?? "Queued")
    : undefined;
  const when = run.finished ?? run.run?.finished;
  return (
    <div className="grid gap-2.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-[13px] text-fg-3" data-testid="job-status" data-status={run.status}>
        <RunPill status={run.status}>{label}</RunPill>
        {why && <span data-testid="queued-why">{why}</span>}
        {run.reply?.status === "running" && <span className="text-fg-2">answering you</span>}
        {brief && when && <span className="tnum">{ago(when, now)}</span>}
        <StopControl task={run.task} run={run} />
      </div>
    </div>
  );
}

const SETTLED: Run["status"][] = ["waiting", "done", "failed", "stopped"];

/** What goes beside the conversation on a wide detail, or under one fold on a narrow one (todo tr0s): time
 *  and estimates, files, and how the run went. The page itself is what was asked, the steps and the talk. */
const SIDE = ["files", "history"] as const;
/** The frame's side panel for this task (components/SidePanel.tsx): alone when this window shows only it. */
function useSide(task: Task) {
  const only = useInfoOnly();
  return { parts: SIDE, item: task.id, title: task.title, only };
}

/** What a verb that may take the item out of its section does with the open detail (lib/advance.ts): the
 *  next item opens once it has left, or the list. */
function useArm(id: string) {
  const ui = useUI();
  return () => ui.arm(id);
}

/** A Claude task: the one transcript (components/Thread.tsx) in the conversation part, its status as the
 *  transcript's last line; how it got there (model, cost, folder, every file it touched) in files and history. */
function JobFrame({ task, run, head, foot, chats }: { task: Task; run: Run } & Shell) {
  const side = useSide(task);
  const { now, tasks, edit, archive, runAgain, readOnly, activityFor, artifactsFor } = useStore();
  const notes = useNotesEditing(task);
  const arm = useArm(task.id);
  const p = progress(tasks, task.id);
  const a = activityFor(task.id);
  // `#/i/run/<key>` (F12): an earlier run of this task (a repeating one has one per cycle) shows every run's steps,
  // and the Details fold opens, so the transcript can scroll to it
  const wantRun = useUI().route.params.get(RUN_PARAM);
  const aimed = !!wantRun && runOwner(wantRun).id === task.id;
  const { steps } = useJobSteps(task, run, aimed && wantRun !== run.run?.key);
  const running = run.status === "running";
  const done = run.status === "done";
  const latest = a?.runs.find((x) => x.key === run.run?.key);
  const files = latest?.files ?? [];
  const all = a?.artifacts ?? artifactsFor(task.id) ?? []; // its own, and its subtasks' deliverables and attachments
  const artifacts = all.filter((x) => !x.attached);
  const replies = latest?.replies ?? [];
  const items = useMemo(() => jobItems(task, steps, run), [task, steps, run]);
  const settled = SETTLED.includes(run.status);
  // finished: the result leads as a summary card; notes, steps and the rest of the result wait under one
  // Details (MTD-cymbmm, docs/design-declutter.md P5). A reply starts it again and the page is a transcript again.
  const summed = done && !!task.assignee_result && !notes.editing;
  const asked = useMemo(() => askedLine(splitNotes(task.notes).mine), [task.notes]);

  const askedPart = notes.editing ? <Notes task={task} title="What you asked" editing setEditing={notes.setEditing} />
    : !readOnly && <details className="group" data-testid="what-you-asked">
        <summary className="flex min-h-10 cursor-pointer list-none items-center gap-1.5 text-[13.5px] text-fg-3 hover:text-fg"><ChevronRight className="size-3.5 transition-transform group-open:rotate-90" />What you asked: edit</summary>
        <div className="mt-2"><Notes task={task} title="What you asked" foldClaude={settled} editing={false} setEditing={notes.setEditing} /></div>
      </details>;
  const checklist = (p.total > 0 || !done) && <Checklist parent={task.id} live={running} foldDone={settled} />;
  const thread = (
    <section className="grid grid-cols-1 gap-5" data-testid="conversation" aria-label="Conversation">
      <Thread task={task} items={items} artifacts={all} run={run} steps={steps} replies={replies} status={<JobStatus run={run} brief={settled} />} summarized={summed} />
    </section>
  );
  const rest = summed ? summary(task.assignee_result!).rest : [];
  const tools = steps.filter((s) => s.kind === "tool").length;

  return <Frame frame="claude" side={side} parts={{
    header: <>
      {head}
      {summed && <SummaryCard text={task.assignee_result!} asked={asked} about={task.id} at={run.finished ?? undefined}
        files={artifacts.length > 0 ? <ArtifactList artifacts={artifacts} task={task.id} /> : undefined} />}
    </>,
    properties: <Properties task={task} onNotes={notes.onNotes} />,
    // the transcript opens with his words; the editor stays one tap away
    notes: !summed && askedPart,
    subtasks: !summed && checklist,
    conversation: <>
      {summed ? (
        <DetailsFold open={aimed} text={`${task.assignee_result}\n${task.notes}`}
          hint={detailsHint([...rest.map((x) => x.title), tools > 0 && `${tools} ${tools === 1 ? "step" : "steps"}`, p.total > 0 && `${p.total} subtasks`, "what you asked"])}>
          {askedPart}{checklist}{thread}
        </DetailsFold>
      ) : thread}
      {!readOnly && (done || run.status === "waiting" || run.status === "failed" || run.status === "stopped" || (run.status === "queued" && !run.reply)) && (
        <div className="flex flex-wrap gap-2">
          {(done || run.status === "waiting" || run.status === "failed" || run.status === "stopped") && <Button variant="secondary" onClick={() => runAgain(task.id)}><RotateCcw />Run again</Button>}
          {run.status === "queued" && !run.reply && <Button variant="secondary" onClick={() => void edit(task.id, { assignee: null })}><X />Take back</Button>}
          {done && <Button variant="ghost" onClick={() => { arm(); archive(task.id); }}><Archive />Archive</Button>}
        </div>
      )}
    </>,
    chats,
    files: <>
      {artifacts.length > 0 && !summed && (
        <Section title="Deliverables" right={<span className="text-[13px] text-fg-3 tnum">{artifacts.length}</span>}>
          <ArtifactList artifacts={artifacts} task={task.id} />
        </Section>
      )}
      <Attachments task={task} artifacts={all} />
      {files.length > 0 && (
        <details className="group" data-testid="scratch-files">
          <summary className="flex cursor-pointer list-none items-center gap-1.5 py-1 text-[13px] text-fg-3 hover:text-fg">
            <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" />Every file it touched <span className="tnum">({files.length})</span>
          </summary>
          <div className="mt-2"><FileList task={task.id} files={files} now={now} /></div>
        </details>
      )}
    </>,
    history: <>
      <TimeSection task={task} isJob running={running} />
      {run.status !== "queued" && (
        <div className="grid gap-1">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-fg-3" data-testid="run-meta"><RunMeta run={run} /></div>
          <RunFolder run={run} />
        </div>
      )}
      {foot}
    </>,
  }} />;
}

/** A chat (docs/chat.md): the same frame and the same transcript as a Claude task; its header carries
 *  where it runs, what it is about, and an incognito chat's keep / erase controls. */
function ChatFrame({ task, run, head }: { task: Task; run: Run | undefined; head: ReactNode }) {
  const { keepChat, eraseChat, readOnly, folders } = useStore();
  const ui = useUI();
  const cwd = run?.cwd || task.assignee_cwd;
  const inc = isIncognito(task);
  // Where the chat is filed (todo pq1p): its project or topic folder, which Alex can change here; the
  // dispatcher moves the conversation there before its next turn (chatmove.follow, docs/chat.md "Topic folders").
  const filed = !inc && task.assignee_cwd ? chatProjectOf(task, folders)?.label ?? folderLabel(task.assignee_cwd) : null;
  return <Frame frame="chat" parts={{
    header: <>
      {head}
      <div className="-mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[13px] text-fg-3" data-testid="chat-head">
        {run && <StopControl task={task.id} run={run} />}
        {filed && !readOnly
          ? <button type="button" data-write data-testid="chat-folder" data-value={task.assignee_cwd ?? ""} aria-label={`Filed in ${filed}: change`}
              title={`${task.assignee_cwd}: where this chat is filed. Change it to move the chat.`} onClick={() => ui.setPick({ verb: "folder", ids: [task.id] })}
              className="inline-flex min-h-8 min-w-0 items-center gap-1 rounded-md text-fg-2 hover:text-fg pointer-coarse:min-h-10">
              <FolderOpen className="size-3.5 shrink-0" /><span className="truncate">{filed}</span></button>
          : filed ? <span className="inline-flex min-w-0 items-center gap-1" data-testid="chat-folder"><FolderOpen className="size-3.5 shrink-0" /><span className="truncate">{filed}</span></span>
          : cwd && <span className="truncate font-mono text-[12.5px]">{shortPath(cwd)}</span>}
        {task.chat?.about && <AboutLink id={task.chat.about} />}
        {inc && <span data-testid="chat-incognito"><Pill icon={<EyeOff />}>Incognito</Pill></span>}
        {inc && <span data-testid="chat-erase-when">{erasedText(keepOf(task))}</span>}
        {!readOnly && inc && <select value={keepOf(task) ?? ""} aria-label="Keep this chat" title={erasedText(keepOf(task))} data-write data-testid="chat-keep"
          onChange={(e) => { void keepChat(task.id, parseKeep(e.target.value)); }}
          className="h-8 rounded-lg border border-line-strong bg-raised px-1.5 text-[13px] text-fg-2 outline-none">
          {KEEP_CHOICES.map((c) => <option key={c.label} value={c.value ?? ""}>{c.value === null ? "Erase when I leave" : `Keep ${c.label} idle`}</option>)}
        </select>}
        {!readOnly && inc && <Button variant="ghost" size="sm" aria-label="End and erase chat" title="End and erase chat" data-write data-testid="chat-erase"
          onClick={async () => { if (window.confirm("Erase this chat? It can't be undone.") && await eraseChat(task.id)) ui.open(null); }}><Trash2 />End &amp; erase</Button>}
      </div>
    </>,
    conversation: <ChatThread task={task} />,
  }} />;
}

/** A chat's transcript: the chat page's conversation, and (`inline`) the one drawn inside the task it is about
 *  (components/TaskChats.tsx). */
export function ChatThread({ task, inline }: { task: Task; inline?: boolean }) {
  const { activityFor, runs, chatOutbox } = useStore();
  const a = activityFor(task.id);
  const run = runFor(runs, task.id);
  const items = useMemo(() => chatItems(task, a?.steps ?? []), [task, a?.steps]);
  const waiting = chatOutbox(task.id);
  return (
    <section className="grid grid-cols-1 gap-5" data-testid={inline ? "chat-thread" : "conversation"} aria-label="Conversation">
      <Thread task={task} items={items} artifacts={a?.artifacts} run={run} steps={a?.steps ?? []} replies={a?.runs.flatMap((r) => r.replies)} waiting={waiting} />
    </section>
  );
}

function AboutLink({ id }: { id: string }) {
  const { task } = useStore();
  const t = task(id);
  return <a href={`#${refPath({ kind: "task", id })}`} data-testid="chat-about" className="min-w-0 truncate text-fg-2 hover:text-fg hover:underline">About: {t ? t.title : id}</a>;
}

/** The one composer, pinned under every item's page and mounted once (docs/design-ground-up-ui.md 4.4,
 *  item 4). What it does, its placeholder and its words are lib/composer.ts's; the Chat button beside
 *  Send opens a chat about the item with what was typed (todo 8fgc); files dropped on the strip are
 *  staged in the box (todo qtam). A reply to a Needs you item arms advance. */
function Composer({ task, run, phone, tc, chatMode, setChatMode, focusN }: { task: Task; run: Run | undefined; phone: boolean; tc: TaskChat; chatMode: boolean; setChatMode: (on: boolean) => void; focusN: number }) {
  const { reply, handBack, activityFor, runs, online, readOnly } = useStore();
  const ui = useUI();
  const kit = useChatFiles();
  const root = useRef<HTMLDivElement>(null);
  // the caret goes into the box when chat mode is asked for (the menu, Shift+C, the Chat button with nothing typed)
  useEffect(() => { if (focusN) root.current?.querySelector("textarea")?.focus(); }, [focusN]);
  const a = activityFor(task.id);
  const inc = !!task.chat && isIncognito(task);
  const talk = chatMode && !task.chat;   // the box is talking to a chat about this task, in place (docs/design-panes.md 7.2)
  const quote = talk || task.chat ? tc.quote : null;   // selected text the next message is about (F10)
  const c = talk
    ? chatComposer(tc.active ? runFor(runs, tc.active.id) : undefined, { online, readOnly, canReply: tc.active ? activityFor(tc.active.id)?.can_reply : undefined, incognito: false })
    : task.chat
    ? chatComposer(run, { online, readOnly, canReply: a?.can_reply, incognito: inc })
    : composerFor(run, { online, readOnly, canReply: a?.can_reply });
  const pad = phone ? "px-3 pb-[max(10px,env(safe-area-inset-bottom))] pt-2.5" : "px-5 pb-3 pt-3";
  if (!c) {
    const hint = task.chat && !readOnly ? chatHint({ online, incognito: inc }) : "";
    return hint ? <div className={cn("shrink-0 border-t border-line bg-canvas/95", pad)}><p className="mx-auto max-w-(--page-max) px-1 py-2 text-center text-[13px] text-fg-3">{hint}</p></div> : null;
  }
  // files go up to the chat they are sent in; a chat that does not exist yet cannot take them
  const target = talk ? tc.active?.id : task.id;
  const can = online && !readOnly && !inc && !!target; // an incognito chat leaves no files in Drive
  const footer = phone || talk ? undefined : c.via === "reply" && run?.session && !task.chat ? <>{c.footer}<span className="ml-2 font-mono">{run.session.slice(0, 8)}</span></> : c.footer;
  // the Chat button beside Send: what is typed goes to this task's chat; nothing typed just turns chat mode on
  const onChat = async (m: string) => {
    setChatMode(true);
    if (!m) { root.current?.querySelector("textarea")?.focus(); return true; }
    return tc.send(m);
  };
  return (
    <div ref={root} data-testid="composer" data-mode={c.mode} {...(can ? kit.drop : {})}
      className={cn("shrink-0 border-t bg-canvas/95 backdrop-blur-xl", "border-line", pad, can && kit.over && "shadow-[inset_0_0_0_2px_var(--color-accent)]")}>
      {talk && (
        <div className="mx-auto mb-1.5 flex w-full max-w-(--page-max)">
          <span className="inline-flex h-7 items-center gap-1 rounded-full bg-well pl-2.5 pr-1 text-[13px] text-fg-2" data-testid="chat-mode">
            <MessageCircle className="size-3.5 text-claude" />Chat about this task
            <button type="button" aria-label="Stop chatting about this task" data-testid="chat-mode-off" onClick={() => { setChatMode(false); tc.setQuote(null); }}
              className="grid size-5 place-items-center rounded-full text-fg-3 hover:bg-white/[0.08] hover:text-fg"><X className="size-3.5" /></button>
          </span>
        </div>
      )}
      {!talk && !task.chat && tc.chats.length > 0 && (
        // the page shows a chat right above the box, so say where Send goes when it is not that chat (todo jxsx)
        <div className="mx-auto mb-1.5 flex w-full max-w-(--page-max)">
          <span className="inline-flex h-7 items-center gap-1.5 rounded-full bg-well pl-2.5 pr-1 text-[13px] text-fg-2" data-testid="task-mode">
            {run?.session ? "To the task's job, not the chat" : "To the task, not the chat"}
            <button type="button" data-testid="chat-mode-on" onClick={() => { setChatMode(true); root.current?.querySelector("textarea")?.focus(); }}
              className="inline-flex h-5 items-center gap-1 rounded-full px-1.5 text-claude hover:bg-white/[0.08]"><MessageCircle className="size-3.5" />Chat instead</button>
          </span>
        </div>
      )}
      {quote && <QuoteChip quote={quote} onClear={() => tc.setQuote(null)} />}
      <FilesReplyBox variant="pinned" className="mx-auto w-full max-w-(--page-max)" label={c.label} placeholder={talk && !tc.active ? "Ask Claude about this…" : c.placeholder} offlineOk={c.offlineOk}
        task={target ?? task.id} kit={kit} canAttach={can} onChat={task.chat || talk ? undefined : onChat} footer={footer}
        onSend={talk ? async (m, ids) => tc.send(m, ids)
          : c.via === "reply" ? async (m, ids) => { if (c.needs) ui.arm(task.id); const ok = await reply(task.id, m, ids, quote); if (ok && quote) tc.setQuote(null); return ok; } : async (m) => { if (c.needs) ui.arm(task.id); await handBack(task.id, m); return true; }} />
    </div>
  );
}

export function TaskPage({ id, onClose }: { id: string; onClose: () => void }) {
  const { task, runs, now, version, loadDetail, watchActivity, markSeen, unarchive, readOnly, activityFor, isHiddenRef, setHidden } = useStore();
  const ui = useUI();
  const t = task(id);
  const phone = ui.layout === "phone";
  const run = t ? runFor(runs, t.id) : undefined;
  const isJob = !!run || !!t?.chat;
  useTabTitle(t?.title, ITEM);
  // The first paint is from the cache; the requests go once it is on screen (4.4, item 8).
  useEffect(() => afterPaint(() => { loadDetail(id); }), [id, version]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => afterPaint(() => { if (run && isUnread(run)) markSeen(id, true); }), [id, run?.run?.seen, run?.status]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => (isJob ? afterPaint(() => watchActivity(id)) : undefined), [id, isJob, watchActivity]);
  useChatLeave(t?.chat ? t : undefined);
  // `?only=info` draws just the side panel, in its own window or full screen; left over after leaving full screen, it goes
  const infoOnly = useInfoOnly() && !t?.chat;
  const strayOnly = !ui.solo && ui.route.params.has(ONLY);
  useEffect(() => { if (strayOnly) setParam(ONLY, null, true); }, [strayOnly]);
  const a = activityFor(id);
  const scroller = useRef<HTMLDivElement>(null);
  const grow = a?.steps.reduce((m, s) => Math.max(m, s.id * 10 + s.rev), 0) ?? 0;
  const live = !!t?.chat || run?.status === "running";
  const onScroll = useOpenAt(scroller, id, !!a, `${grow}:${run?.status}`, live);
  const find = useItemFindPage(id, scroller, isPage(ui.layout));
  // Chat about this task, in place (docs/design-panes.md 7.2): the composer's chat mode, held here so the menu, Shift+C,
  // the Chat button and the Chats part all reach it. Leaving the page ends it; a page never opens in it.
  const tc = useTaskChat(id);
  // It outlives the page being left or re-drawn (todo jxsx): Alex's choice is kept for the session, and a page he
  // was just chatting on opens in chat mode (lib/composer.ts chatModeAtOpen). TaskPage is keyed by the task's id.
  const [chatMode, setChatModeNow] = useState(() => !t?.chat && chatModeAtOpen(storedChatMode(id), tc.chats[0] && (tc.chats[0].chat?.said || tc.chats[0].created), run?.reply?.time, Date.now()));
  const setChatMode = (on: boolean) => { rememberChatMode(id, on); setChatModeNow(on); };
  const [focusN, setFocusN] = useState(0);
  const enterChat = (fresh = false) => { if (fresh) tc.startNew(); setChatMode(true); setFocusN((n) => n + 1); };
  // "Chat about this" on text selected in this page (and the inline chat in it) comes here, not to the new-chat
  // screen (F10): chat mode on, the passage as the next message's quote. On a chat's own page it quotes into its reply.
  useChatInPlace((on) => {
    if (on.about !== id || !t || t.archived || readOnly) return false;
    if (on.quote !== undefined) tc.setQuote(on.quote);
    if (t.chat) setFocusN((n) => n + 1); else enterChat();
    return true;
  });
  useEffect(() => {
    const r = ui.editReq;
    if (!r || r.id !== id || r.field !== "chat" || !t || t.chat || t.archived) return;
    ui.clearEdit();
    enterChat();
  }, [ui.editReq, id, !!t]); // eslint-disable-line react-hooks/exhaustive-deps
  // the project the task works in (MTD-aztc61): `docs/x.md` in its notes and results opens that doc
  const docBase = useProjectBase(t?.assignee_cwd || run?.cwd, true);
  if (!t) return <div className="grid h-full place-items-center p-8 text-center text-fg-3">{version ? "That task isn't on this list (yet)." : "Loading…"}</div>;
  const hiddenSelf = isHiddenRef(`task:${t.id}`);

  const head = <>
    <div className="flex items-start gap-3">
      {isJob && <ClaudeMark running={run?.status === "running"} size={16} className="mt-0.5" />}
      <TitleEditor key={t.id} task={t} clamp={4} display={capturedOnce(t) ? t.capture!.text : undefined}
        className={ui.layout === "desktop" ? "text-[24px] leading-[31px]" : "text-[20px] leading-[26px]"} />
    </div>
    {t.capture?.source === "watch" && t.capture.text.trim() && norm(t.capture.text) !== norm(t.title) && !norm(t.notes).includes(norm(t.capture.text)) && (
      <p className="-mt-3 line-clamp-4 whitespace-pre-line text-[13.5px] leading-[19px] text-fg-3" data-testid="said-on-watch">Said on the watch: “{t.capture.text.trim()}”</p>
    )}
    {hiddenSelf && !t.archived && (
      <div className="flex items-center gap-3 rounded-xl border border-line-strong bg-raised py-2 pl-4 pr-2 text-[14px] text-fg-2" data-testid="hidden-banner">
        <span className="min-w-0 flex-1">Hidden. It is out of your lists; nothing else about it changed.</span>
        <Button variant="ghost" data-write data-testid="unhide-ref" disabled={readOnly} onClick={() => void setHidden(`task:${t.id}`, false)} className="shrink-0 text-fg-2 hover:text-fg"><Eye />Unhide</Button>
      </div>
    )}
    {t.archived && (
      <div className="flex items-center gap-3 rounded-xl border border-line-strong bg-raised py-2 pl-4 pr-2 text-[14px] text-fg-2" data-testid="archived-banner">
        <span className="min-w-0 flex-1">Archived {ago(t.archived, now)}. It is out of every list; nothing was deleted.</span>
        <Button variant="ghost" data-write data-testid="unarchive" disabled={readOnly} onClick={() => unarchive(t.id)} className="shrink-0 text-fg-2 hover:text-fg"><RotateCcw />Unarchive</Button>
      </div>
    )}
  </>;
  const chats = !t.chat && <TaskChats about={t.id} tc={tc} onNew={() => enterChat(true)} />;
  const foot = (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-fg-4 tnum">
      <span>Created {t.created ? shortDate(t.created, now) : "?"}</span>
      <span className="font-mono">{t.id}</span>
      {!isJob && <Pill tone="neutral" className="h-5 text-[11px]">App, Keep, Voice</Pill>}
    </div>
  );

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas" data-testid={t.chat ? "chat" : "task-page"} data-task-id={t.id} data-chat-about={t.id}>
      <TopBar task={t} onClose={onClose} phone={phone} onFind={find.show} onChat={() => enterChat()} />
      {find.bar}
      <FindCtx.Provider value={find.f}><InDoc base={docBase}><div ref={scroller} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto">
        <div className={cn("mx-auto grid w-full grid-cols-1 max-w-(--page-max) gap-6", phone ? "px-(--pad-x) pb-6 pt-4" : "px-(--pad-x) pb-12 pt-6")}>
          {t.chat ? <ChatFrame key={t.id} task={t} run={run} head={head} />
            : run ? <JobFrame key={t.id} task={t} run={run} head={head} foot={foot} chats={chats} />
            : <ChoreFrame key={t.id} task={t} head={head} foot={foot} chats={chats} />}
        </div>
      </div></InDoc></FindCtx.Provider>
      {!t.archived && !infoOnly && <Composer key={t.id} task={t} run={run} phone={phone} tc={tc} chatMode={chatMode} setChatMode={setChatMode} focusN={focusN} />}
    </div>
  );
}

export function EmptyDetail() {
  const { tasks, now, settings } = useStore();
  const ui = useUI();
  const g = todayGroups(tasks, now, hidesChores(settings), hidesSubtasks(settings));
  const due = g.overdue.length + g.today.length; // Alex's own (the housekeeper's are folded away on Today)
  const keys = KEY_SUMMARY;
  return (
    <div className="grid h-full place-items-center p-10">
      <div className="w-full max-w-[340px] text-center">
        <div className="mx-auto mb-5 grid size-14 place-items-center rounded-2xl border border-line bg-raised"><Check className="size-6 text-fg-3" strokeWidth={2.4} /></div>
        <div className="text-[17px] font-semibold text-fg">{due ? `${due} ${due === 1 ? "thing" : "things"} due` : "All clear"}</div>
        <div className="mt-1 text-[14px] text-fg-3">Pick a task, or drive it from the keyboard.</div>
        <div className="mt-6 grid grid-cols-2 gap-x-6 gap-y-2.5 text-left text-[13px]">
          {keys.map(([k, l]) => (
            <div key={k} className="flex items-center justify-between gap-2"><span className="text-fg-3">{l}</span><span className="flex gap-1">{k.split(" ").map((p) => <Kbd key={p}>{p}</Kbd>)}</span></div>
          ))}
        </div>
        <div className="mt-6 flex justify-center gap-5 text-[13px]">
          <button type="button" onClick={() => ui.setHelp(true)} className="text-fg-3 underline decoration-fg-4 underline-offset-4 hover:text-fg">All shortcuts</button>
          <button type="button" onClick={() => ui.setPalette(true)} className="text-fg-3 underline decoration-fg-4 underline-offset-4 hover:text-fg">All commands</button>
        </div>
      </div>
    </div>
  );
}
