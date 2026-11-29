import { CalendarCheck2, ChevronDown, Plus, Sparkle, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useState } from "react";
import { dayOf } from "@/lib/dates";
import { chipLabel, filingOf, typedTerms, viewChips, type Chip } from "@/lib/filing";
import type { Route } from "@/lib/router";
import type { Task } from "@/data/types";
import { titleAndNotes, useStore } from "@/data/store";
import { INBOX, listName, listValue } from "@/data/lists";
import { cn } from "@/lib/utils";
import { LAUNCH } from "@/launch";
import { useUI } from "@/ui-state";
import { AttachTools, StagedFiles, uploadLater, useChatFiles } from "./ChatAttach";
import { Kbd } from "./ui/kbd";
import { Dialog, SheetContent } from "./ui/sheet";
import { echoGuard } from "@/lib/imeEcho";
import { holdScroll } from "@/lib/autogrow";
import { readLast, writeLast, type Kind } from "@/lib/sendkind";   // which send button was used last

const DRAFT_KEY = "magictodo.draft.main";   // one key per place a box lives
const readDraft = () => { try { return localStorage.getItem(DRAFT_KEY) ?? ""; } catch { return ""; } };
/** `draft` (trimmed) is the start of a message captured in the last 3 days: it was sent already.
 *  Short drafts never count, so a new "buy milk" is not taken for an old one. */
export const wasSent = (draft: string, tasks: { capture: { text: string; time: string } | null }[], now: number) =>
  draft.length >= 20 && tasks.some((t) => !!t.capture && now - Date.parse(t.capture.time) < 3 * 86_400_000
    && t.capture.text.trim().startsWith(draft));
const writeDraft = (v: string) => { try { v ? localStorage.setItem(DRAFT_KEY, v) : localStorage.removeItem(DRAFT_KEY); } catch { /* no storage: the box still works */ } };
const coarse = () => typeof matchMedia === "function" && matchMedia("(pointer: coarse)").matches;

const chip = "inline-flex h-9 items-center gap-1.5 rounded-full border px-3 text-[13.5px] font-medium transition-colors";

type Kit = ReturnType<typeof useChatFiles>;

/** The open view's filter: the Tasks screen's and the calendar's `q` (a saved view opens there with its query). The
 *  other screens' built-in views file nothing (their filters are statuses), so Add starts plain there. */
const viewQuery = (r: Route) => (r.screen === "all" || r.screen === "cal" ? r.params.get("q") ?? "" : "");

/** `under:` names a task as `todo show` takes it: an id or a title. Unknown or ambiguous: no chip. */
function resolveTask(tasks: Task[], name: string): Task | null {
  const byId = tasks.find((t) => t.id === name);
  if (byId) return byId;
  const k = name.trim().toLowerCase();
  const hits = tasks.filter((t) => !t.archived && t.title.toLowerCase() === k);
  return hits.length === 1 ? hits[0] : null;
}

/** One removable chip: the view's term or a typed one (typed: a dashed edge; removing it leaves the word in the text). */
function TermChip({ c, label, typed, onRemove }: { c: Chip; label: string; typed?: boolean; onRemove: () => void }) {
  return (
    <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={onRemove} data-testid="capture-chip" data-chip={c.raw} data-typed={typed ? "" : undefined}
      aria-label={typed ? `Keep ${c.raw} as text` : `Remove ${label}`} title={typed ? `Typed ${c.raw}: tap to keep it as text` : `From this view (${c.raw}): tap to remove`}
      className={cn(chip, "shrink-0 gap-1 pr-2 text-fg", typed ? "border-dashed border-fg-3" : "border-fg-4")}>
      {label}<X className="size-3.5 opacity-60" />
    </button>
  );
}

/** The box, its optional chips, the attach icons and the two send buttons. `sheet`: the phone's capture
 *  sheet (chips, grows to half the screen); `bar`: the tablet/desktop bar (buttons show while it is
 *  focused or has text). `kit`: the staged photos, recordings and files (todo rrfw), owned by the caller
 *  so they outlive the phone's sheet closing by mistake. */
function CaptureBox({ variant, onSent, kit }: { variant: "sheet" | "bar"; onSent?: () => void; kit: Kit }) {
  const { capture, readOnly, conn, lists, online, edit, notify, announceAdded, tasks, now: nowStr } = useStore();
  const { files, rec } = kit;
  const canAttach = online && !readOnly;   // uploads need the server
  const ui = useUI();
  const sheet = variant === "sheet";
  const today = dayOf(nowStr);
  // UI 16: Add opens with the view's filing terms as chips (list, tags, priority, one due day, parent; never who:).
  const viewQ = viewQuery(ui.route);
  const inherited = useMemo(() => viewChips(viewQ, today).flatMap((c) => {
    if (c.key !== "under") return [c];
    const t = resolveTask(tasks, c.value);
    return t ? [{ ...c, value: t.id }] : [];
  }), [viewQ, today, tasks]);
  const titleOf = (id: string) => tasks.find((t) => t.id === id)?.title ?? null;
  const routeList = inherited.find((c) => c.key === "list")?.value ?? null;
  const ref = ui.captureRef;
  // The box owns its text: it is uncontrolled, React never writes its value, and send reads the
  // element's own value. Every input event keeps a copy on the device (MTD-a8yfeq).
  const [initial] = useState(() => readDraft());
  const [has, setHas] = useState(initial.length > 0);
  const [focus, setFocus] = useState(false);
  const [last, setLast] = useState<Kind>(readLast);
  // The sheet's own chips take the view's list, due today and Important; the bar shows every term as a removable chip.
  const [dueToday, setToday] = useState(() => sheet && inherited.some((c) => c.key === "due" && c.value === today));
  const [important, setImportant] = useState(() => sheet && inherited.some((c) => c.key === "p" && c.value === "high"));
  const [chosen, setChosen] = useState<string | null>(routeList);   // the List chip, preset inside a list
  const [dropped, setDropped] = useState<{ q: string; raws: string[] }>({ q: viewQ, raws: [] });   // removed until the view changes
  const gone = dropped.q === viewQ ? dropped.raws : [];
  const byToggle = (c: Chip) => sheet && (c.key === "list" || (c.key === "due" && c.value === today) || (c.key === "p" && c.value === "high"));
  const viewChipsShown = inherited.filter((c) => !gone.includes(c.raw) && !byToggle(c));
  // 7.2 (taken default yes): explicit terms typed in this box become chips and leave the title; the record keeps the line.
  const [text, setText] = useState(initial);
  // A draft that is already a task (it was sent, the clear was missed) is dropped when the tasks arrive,
  // if the box still holds it untouched (todo 930w: the sent message kept coming back in every new Add).
  // Checked on every arrival of tasks while the box is untouched: the first snapshot may predate the send.
  useEffect(() => {
    if (!tasks.length) return;
    const el = ref.current, d = initial.trim();
    if (!el || !d || el.value !== initial || !wasSent(d, tasks, Date.parse(nowStr) || Date.now())) return;
    el.value = "";
    writeDraft("");
    setHas(false);
    setText("");
    fit();
  }, [tasks]); // eslint-disable-line react-hooks/exhaustive-deps
  const [echo] = useState(echoGuard);   // the keyboard re-adding the last dictated phrase after a send (todo qnrg)
  const [kept, setKept] = useState<string[]>([]);   // typed terms whose chip was removed: plain words again
  const typed = useMemo(() => typedTerms(text, today, new Set(kept)), [text, today, kept]);
  const open = sheet || focus || has || files.staged.length > 0 || rec.recording;
  const max = sheet ? Math.round(innerHeight * 0.5) : 200;

  const fit = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    holdScroll(el, () => {
      el.style.height = "";
      if (el.value) el.style.height = Math.min(Math.max(el.scrollHeight, el.clientHeight), max) + "px";
    });
  }, [ref, max]);
  useLayoutEffect(fit, [fit, open]);
  // Opened from a launcher shortcut or a share: the bar (tablet, desktop) takes focus, the cursor after any shared text.
  useEffect(() => {
    const el = ref.current;
    if (!sheet && LAUNCH.capture && el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); fit(); LAUNCH.capture = false; }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const submit = (kind: Kind) => {
    const el = ref.current;
    if (!el || readOnly) return;
    const raw = el.value;
    if (!raw.trim() || rec.recording) return;
    // With files, a job for Claude is made unassigned and handed over once they are up, so it never starts without them.
    const items = files.staged.map(({ blob, name }) => ({ blob, name }));
    const later = items.length > 0 && kind === "claude";
    // The draft becomes exactly what is sent: the last input event can miss the keyboard's final words
    // (Gboard voice typing), and a stale shorter draft then outlived the send and came back (todo 930w).
    writeDraft(raw);
    // Later chips win: the view's, then the sheet's own (List, Today, Important), then what was typed.
    const parsed = typedTerms(raw, today, new Set(kept));
    const toggles: Chip[] = sheet ? [
      ...(chosen ? [{ key: "list", value: chosen, raw: "list:" + chosen } as Chip] : []),
      ...(dueToday ? [{ key: "due", value: today, raw: "due:today" } as Chip] : []),
      ...(important ? [{ key: "p", value: "high", raw: "p:high" } as Chip] : []),
    ] : [];
    const f = filingOf([...viewChipsShown, ...toggles, ...parsed.chips]);
    const done = capture(parsed.chips.length ? parsed.text : raw, {
      list: listValue(f.list), tags: f.tags, due: f.due, priority: f.priority ?? undefined, every: f.every, parent: f.parent,
      assignee: kind === "claude" && !later ? "claude" : null, typed: raw,
    });   // has taken the text
    if (items.length) {
      files.clear();
      void done.then(async (id) => {
        if (!id) return;
        const failed = await uploadLater(id, items);
        if (failed.length) notify({ tone: "error", title: `Couldn't attach ${failed.join(", ")}`, detail: "The task was added without it. Attach it from the task's page." });
        if (later) void edit(id, { assignee: "claude" }, { assignee: "claude" });
      });
    }
    writeLast(kind);
    setLast(kind);
    el.value = "";
    echo.sent(raw);
    setHas(false);
    setText("");
    setKept([]);
    setToday(false);
    setImportant(false);
    fit();
    if (sheet) { try { navigator.vibrate?.(12); } catch { /* no haptics */ } onSent?.(); }
    // The draft goes only once the capture is in the answer or the outbox, and only if nothing new was typed since.
    void done.then((ok) => {
      if (ok !== false) { if (readDraft() === raw) writeDraft(""); announceAdded(ok, titleAndNotes(raw).title); }
      else if (ref.current && !ref.current.value) { echo.cancel(); ref.current.value = raw; setHas(true); setText(raw); fit(); }   // refused: give it back (a closed sheet keeps it as the draft)
    });
  };

  const send = (kind: Kind, label: string, key: string) => (
    <button
      type="button"
      onMouseDown={(e) => e.preventDefault()}
      onClick={() => submit(kind)}
      disabled={!has || readOnly || rec.recording}
      data-write
      data-testid={`send-${kind}`}
      data-track={kind === "claude" ? "capture-claude" : "capture-add"}
      aria-label={kind === "claude" ? "Give to Claude" : "Add"}
      className={cn(
        "inline-flex h-11 min-w-0 flex-1 items-center justify-center gap-2 rounded-full px-5 text-[15px] font-semibold transition-[transform,box-shadow] active:scale-[0.97] disabled:bg-well disabled:text-fg-4",
        kind === "claude" ? "bg-well text-fg" : "bg-accent text-accent-ink",
        last === kind && has && "ring-2 ring-fg ring-offset-2 ring-offset-overlay",
        !sheet && "h-10 flex-none px-4 text-[14px]",
      )}
      data-last={last === kind ? "" : undefined}
    >
      {kind === "claude" ? <Sparkle className="size-4" fill="currentColor" /> : <Plus className="size-[18px]" strokeWidth={2.5} />}
      {label}
      {!sheet && <span className="hidden font-mono text-[12px] opacity-60 pointer-fine:inline">{key}</span>}
    </button>
  );

  const placeholder = readOnly ? (conn === "login" ? "Sign in to add tasks" : "Connecting…") : conn === "offline" ? "Add a task (kept on this device until back online)" : "Add a task";
  const other: Kind = last === "add" ? "claude" : "add";
  const termChips = <>
    {viewChipsShown.map((c) => <TermChip key={"v" + c.raw} c={c} label={chipLabel(c, today, titleOf)} onRemove={() => setDropped({ q: viewQ, raws: [...gone, c.raw] })} />)}
    {typed.chips.map((c, i) => <TermChip key={"t" + i + c.raw} c={c} typed label={chipLabel(c, today, titleOf)} onRemove={() => setKept((k) => [...k, c.raw])} />)}
  </>;

  return (
    <div className="w-full" {...kit.drop}>
      <div
        className={cn(
          "relative flex items-end gap-2 transition-[border-color,box-shadow] duration-200",
          sheet ? "px-4 pt-4" : cn("rounded-[20px] border bg-overlay p-1 pl-3.5", open ? "border-line-strong shadow-[0_0_0_4px_rgba(200,241,105,0.06),0_20px_50px_-20px_rgba(0,0,0,1)]" : "border-line"),
        )}
      >
        {!open && <Plus className="mb-[11px] size-[18px] shrink-0 text-fg-3" />}
        <textarea
          ref={ref}
          rows={1}
          autoFocus={sheet}
          defaultValue={initial}
          onInput={(e) => { if (echo.isEcho(text, e.currentTarget.value)) { e.currentTarget.value = ""; fit(); return; } writeDraft(e.currentTarget.value); setHas(e.currentTarget.value.length > 0); setText(e.currentTarget.value); fit(); }}
          onFocus={() => setFocus(true)}
          onBlur={() => setFocus(false)}
          onPaste={canAttach ? (e) => { const f = Array.from(e.clipboardData.files); if (f.length) { e.preventDefault(); files.addFiles(f); } } : undefined}
          onKeyDown={(e) => {
            // Dictation and IME end words with Enter-like keys: never act while composing. On touch, Enter is a new line.
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229 && !coarse()) {
              e.preventDefault();
              submit(e.ctrlKey || e.metaKey ? other : last);   // Enter: the ringed button; Ctrl+Enter: the other
            }
            if (e.key === "Escape" && !sheet) { (e.target as HTMLTextAreaElement).blur(); }
          }}
          placeholder={placeholder}
          aria-label="Add a task"
          className={cn(
            "flex-1 resize-none bg-transparent text-[16px] leading-[22px] text-fg outline-none placeholder:text-fg-3",
            sheet ? "max-h-[50dvh] min-h-[96px] overflow-y-auto py-1" : "max-h-[200px] min-h-[38px] py-[9px] leading-[20px]",
            !sheet && open && "min-h-[64px]",
          )}
        />
        {!sheet && !open && <Kbd hint className="mb-[9px] mr-2">N</Kbd>}
      </div>
      {(files.staged.length > 0 || rec.recording) && <div className={sheet ? "px-4 pt-3" : "px-1 pt-2"}><StagedFiles files={files} rec={rec} /></div>}
      {sheet && (
        <div className="flex items-center gap-2 overflow-x-auto px-4 pt-3 [scrollbar-width:none]" data-testid="capture-chips">
          <button type="button" aria-pressed={dueToday} onClick={() => setToday((t) => !t)}
            className={cn(chip, dueToday ? "border-fg bg-white/[0.06] text-fg" : "border-line-strong text-fg-2")}>
            <CalendarCheck2 className="size-4" />Today
          </button>
          <button type="button" aria-pressed={important} onClick={() => setImportant((t) => !t)} data-testid="chip-important"
            className={cn(chip, important ? "border-fg bg-fg/10 font-semibold text-fg" : "border-line-strong text-fg-2")}>
            <span className="text-[15px] font-extrabold leading-none">!</span>Important
          </button>
          <label className={cn(chip, "relative", chosen && chosen !== INBOX ? "border-fg-4 text-fg" : "border-line-strong text-fg-2")}>
            {chosen && chosen !== INBOX ? listName(chosen) : "List"}<ChevronDown className="size-3.5 opacity-70" />
            <select value={chosen ?? INBOX} onChange={(e) => setChosen(e.target.value)} aria-label="List" className="absolute inset-0 w-full cursor-pointer opacity-0">
              {lists.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </select>
          </label>
          {termChips}
        </div>
      )}
      {!sheet && open && (viewChipsShown.length > 0 || typed.chips.length > 0) && (
        <div className="flex flex-wrap items-center gap-1.5 px-1 pt-2" data-testid="capture-chips">{termChips}</div>
      )}
      {open && (
        <div className={cn("flex items-center gap-3", sheet ? "px-4 pb-4 pt-3" : "px-1 pt-2 animate-fade-up")}>
          {!sheet && <span className="min-w-0 flex-1 truncate pl-2 text-[12px] text-fg-3">{typed.chips.length ? "Typed terms become chips" : "Saved as typed"}, Shift+Enter: new line</span>}
          {canAttach && <span className={cn("flex shrink-0", sheet && "-ml-2 -mr-1")}><AttachTools files={files} rec={rec} /></span>}
          {send("add", "Add", last === "add" ? "↵" : "⌃↵")}
          {send("claude", "Claude", last === "claude" ? "↵" : "⌃↵")}
        </div>
      )}
    </div>
  );
}

/** Tablet and desktop: the bar at the top of the list. */
export function CaptureBar({ className }: { className?: string; placement?: "top" | "bottom" }) {
  const kit = useChatFiles();
  return <div className={cn("w-full", className)}><CaptureBox variant="bar" kit={kit} /></div>;
}

/** Phone: the sheet the centre + opens. It unmounts when closed; the draft stays on the device. */
export function CaptureSheet() {
  const ui = useUI();
  const kit = useChatFiles();
  const { rec } = kit;
  useEffect(() => { if (!ui.captureOpen && rec.recording) rec.stop(true); }, [ui.captureOpen, rec]);   // closed mid-recording: keep the clip staged
  return (
    <Dialog open={ui.captureOpen} onOpenChange={ui.setCaptureOpen}>
      <SheetContent side="bottom" title="Add" className="rounded-t-2xl">
        <div data-testid="capture-sheet"><CaptureBox variant="sheet" kit={kit} onSent={() => ui.setCaptureOpen(false)} /></div>
      </SheetContent>
    </Dialog>
  );
}
