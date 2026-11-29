// The editors the task page keeps for itself: repeat, the model for a Claude job, the title and the notes.
// Due, list, priority, tags, the folder, Move and Blocked by are the line with a verb chip since UI 14
// (components/LinePicks.tsx). Each saves straight away through the store (PATCH /api/tasks/{id}). On a phone the
// popovers are bottom sheets, elsewhere anchored to their chip.
import { Check, X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useStore } from "@/data/store";
import type { Task } from "@/data/types";
import { repeatParts } from "@/lib/dates";
import { cn } from "@/lib/utils";
import { holdScroll } from "@/lib/autogrow";
import { useUI } from "@/ui-state";
import { Button } from "./ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/menu";
import { Dialog, DialogTrigger, SheetContent } from "./ui/sheet";
import { Kbd } from "./ui/kbd";

/** A row's editor: bottom sheet on phone, popover elsewhere. */
export function Picker({ title, trigger, children, open, onOpenChange, width = 340 }: {
  title: string; trigger: ReactNode; children: ReactNode; open: boolean; onOpenChange: (o: boolean) => void; width?: number;
}) {
  const { layout } = useUI();
  if (layout === "phone") {
    return (
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogTrigger asChild>{trigger}</DialogTrigger>
        <SheetContent side="bottom" title={title}>
          <div className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-line-strong" />
          <div className="overflow-y-auto px-4 pb-5 pt-3" data-editor={title}>
            <div className="mb-3 text-[16px] font-semibold text-fg">{title}</div>
            {children}
          </div>
        </SheetContent>
      </Dialog>
    );
  }
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent className="p-3" align="start">
        <div style={{ width }} data-editor={title}>
          <div className="mb-2.5 text-[13px] font-semibold text-fg-2">{title}</div>
          {children}
        </div>
      </PopoverContent>
    </Popover>
  );
}

const field = "h-11 w-full rounded-lg bg-well px-3 text-[15px] text-fg outline-none shadow-[inset_0_0_0_1px_var(--color-line-strong)] placeholder:text-fg-3 focus:shadow-[inset_0_0_0_1px_var(--color-fg-4)] [color-scheme:dark]";

// --- repeat ------------------------------------------------------------------------------------

const UNITS = [{ u: "d", label: "days" }, { u: "w", label: "weeks" }, { u: "m", label: "months" }, { u: "y", label: "years" }];

export function RepeatEditor({ task, close }: { task: Task; close: () => void }) {
  const { edit } = useStore();
  const cur = task.repeat ? repeatParts(task.repeat.every) : { n: 1, u: "w" };
  const [n, setN] = useState(String(cur.n));
  const [u, setU] = useState(cur.u);
  const [from, setFrom] = useState<"completion" | "due">(task.repeat?.from ?? "completion");
  const num = Math.max(1, Math.min(999, Number(n) || 1));
  const save = () => {
    const every = `${num}${u}`;
    void edit(task.id, { every, from }, { repeat: { every, from } });
    close();
  };
  return (
    <div className="grid gap-3">
      <div className="flex items-center gap-2">
        <span className="text-[15px] text-fg-2">Every</span>
        <input type="number" inputMode="numeric" min={1} aria-label="Every how many" value={n} onChange={(e) => setN(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && save()} className={cn(field, "w-[72px] text-center tnum [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none")} />
        <div className="grid flex-1 grid-cols-4 gap-1 rounded-lg bg-well p-1 shadow-[inset_0_0_0_1px_var(--color-line-strong)]">
          {UNITS.map((x) => (
            <button key={x.u} type="button" aria-pressed={u === x.u} onClick={() => setU(x.u)}
              className={cn("h-8 rounded-md text-[13px] font-medium pointer-coarse:h-9", u === x.u ? "bg-fg text-black" : "text-fg-2 hover:text-fg")}>
              {num === 1 ? x.label.slice(0, -1) : x.label}
            </button>
          ))}
        </div>
      </div>
      <div className="grid gap-1.5">
        {([["completion", "Counted from when it's done", "Done late? The next one is still a full interval after that day."], ["due", "On a fixed schedule", "The next one is an interval after the due date, whenever it's done."]] as const).map(([v, label, hint]) => (
          <button key={v} type="button" aria-pressed={from === v} onClick={() => setFrom(v)}
            className={cn("flex items-start gap-3 rounded-lg px-3 py-2.5 text-left shadow-[inset_0_0_0_1px_var(--color-line-strong)]", from === v && "bg-white/[0.05] shadow-[inset_0_0_0_1px_var(--color-fg-4)]")}>
            <span className={cn("mt-1 grid size-4 shrink-0 place-items-center rounded-full border", from === v ? "border-accent bg-accent" : "border-fg-4")}>{from === v && <span className="size-1.5 rounded-full bg-accent-ink" />}</span>
            <span><span className="block text-[14.5px] text-fg">{label}</span><span className="block text-[12.5px] leading-[17px] text-fg-3">{hint}</span></span>
          </button>
        ))}
      </div>
      <div className="flex items-center gap-2">
        {task.repeat && <Button variant="ghost" size="sm" onClick={() => { void edit(task.id, { every: null }, { repeat: null }); close(); }}><X />Don't repeat</Button>}
        <Button variant="primary" size="sm" className="ml-auto" onClick={save}><Check />Set</Button>
      </div>
    </div>
  );
}

// --- priority ----------------------------------------------------------------------------------

export const PRIORITY_LABEL = { high: "Important", low: "Someday" } as const;
export const priorityLabel = (p: Task["priority"]) => (p ? PRIORITY_LABEL[p] : "Normal");

// --- model (a Claude job's `model:` tag) ---------------------------------------------------------

const MODEL_HINT: Record<string, string> = { haiku: "Fast and cheap: lookups, small edits", sonnet: "Everyday work", opus: "Hard problems, long tasks" };

export function ModelEditor({ task, close }: { task: Task; close: () => void }) {
  const { settings, setModel } = useStore();
  const choices = (settings?.limits.model as (string | null)[] | undefined) ?? [null, "haiku", "sonnet", "opus"];
  const cur = task.tags.find((t) => t.startsWith("model:"))?.slice(6) ?? null;
  const def = settings?.settings.model;
  // no tag under task_model=auto (todo 6fn9): the dispatcher picks per task
  const auto = settings?.settings.task_model === "auto" && !def;
  const defHint = task.chat ? (auto ? "Sonnet; the chat moves to Opus when it needs to" : def ? `What Settings says (${def})` : "Claude's own default")
    : auto ? "Picked per task: Sonnet for routine work, Opus for hard" : def ? `What Settings says (${def})` : "Claude's own default";
  return (
    <div className="grid gap-1" role="radiogroup" aria-label="Model">
      {choices.map((m) => (
        <button key={m ?? "default"} type="button" role="radio" aria-checked={cur === m} onClick={() => { setModel(task.id, m); close(); }}
          className="flex min-h-11 items-center gap-3 rounded-lg px-3 text-left hover:bg-white/[0.05] aria-checked:bg-white/[0.07] pointer-coarse:min-h-12">
          <span className="min-w-0 flex-1">
            <span className="block text-[15px] text-fg">{m ? m.charAt(0).toUpperCase() + m.slice(1) : "Default"}</span>
            <span className="block text-[12.5px] text-fg-3">{m ? MODEL_HINT[m] ?? "" : defHint}</span>
          </span>
          {cur === m && <Check className="size-4 text-accent" />}
        </button>
      ))}
    </div>
  );
}

// --- title ------------------------------------------------------------------------------------

export function TitleEditor({ task, className, display, clamp }: { task: Task; className?: string; display?: string; clamp?: number }) {
  const { edit, readOnly } = useStore();
  const [editing, setEditing] = useState(false);
  const [v, setV] = useState(task.title);
  const ref = useRef<HTMLTextAreaElement>(null);
  const ui = useUI();
  useEffect(() => { if (!editing) setV(task.title); }, [task.title, editing]);
  // F2 / the palette's "Rename"
  useEffect(() => {
    if (ui.editReq?.id === task.id && ui.editReq.field === "title" && !readOnly) { ui.clearEdit(); setEditing(true); }
  }, [ui.editReq, task.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    holdScroll(el, () => {
      el.style.height = "0px";
      el.style.height = el.scrollHeight + "px";
    });
  }, [v, editing]);
  const save = () => {
    setEditing(false);
    const t = v.replace(/\s+/g, " ").trim();
    if (t && t !== task.title) void edit(task.id, { title: t });
    else setV(task.title);
  };
  const [expanded, setExpanded] = useState(false);
  const [cut, setCut] = useState(false);
  const shown = display ?? task.title;
  const h1 = useRef<HTMLHeadingElement>(null);
  // more than `clamp` lines: show "more" (measured with the clamp on)
  useLayoutEffect(() => {
    const el = h1.current;
    if (!el || !clamp || expanded) return;
    setCut(el.scrollHeight > el.clientHeight + 1);
  }, [shown, clamp, expanded, editing]);
  if (!editing) {
    return (
      <div className="min-w-0 flex-1">
        <h1 ref={h1} className={cn("cursor-text break-words font-semibold tracking-[-0.02em] text-fg", display && "whitespace-pre-line", className)}
          style={clamp && !expanded ? { display: "-webkit-box", WebkitBoxOrient: "vertical", WebkitLineClamp: clamp, overflow: "hidden" } : undefined}
          onClick={() => !readOnly && setEditing(true)} title={readOnly ? undefined : "Edit title"} data-testid="title">{shown}</h1>
        {clamp && (cut || expanded) && (
          <button type="button" onClick={() => setExpanded((v) => !v)} className="mt-1 text-[13.5px] text-fg-3 hover:text-fg" data-testid="title-more">{expanded ? "less" : "more"}</button>
        )}
      </div>
    );
  }
  return (
    <textarea ref={ref} value={v} autoFocus onFocus={(e) => e.currentTarget.select()} aria-label="Title" rows={1}
      onChange={(e) => setV(e.target.value)} onBlur={save}
      onKeyDown={(e) => {
        if (e.key === "Enter") { e.preventDefault(); save(); }
        if (e.key === "Escape") { e.preventDefault(); setV(task.title); setEditing(false); }
      }}
      className={cn("min-w-0 flex-1 resize-none overflow-hidden rounded-lg bg-well px-2 py-0.5 -mx-2 font-semibold tracking-[-0.02em] text-fg outline-none shadow-[inset_0_0_0_1px_var(--color-line-strong)]", className)} />
  );
}

// --- notes ------------------------------------------------------------------------------------

export function NotesEditor({ task, onDone }: { task: Task; onDone: () => void }) {
  const { edit } = useStore();
  const [v, setV] = useState(task.notes);
  const ref = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    holdScroll(el, () => {
      el.style.height = "0px";
      el.style.height = Math.max(120, el.scrollHeight + 2) + "px";
    });
  }, [v]);
  const save = () => { if (v !== task.notes) void edit(task.id, { notes: v }); onDone(); };
  return (
    <div className="grid gap-2">
      <textarea ref={ref} value={v} autoFocus aria-label="Notes" onChange={(e) => setV(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); }
          if (e.key === "Escape") { e.preventDefault(); onDone(); }
        }}
        placeholder="Markdown works: **bold**, - lists, | tables |, [links](https://…), $x^2$"
        className="w-full resize-none rounded-xl bg-raised p-4 text-[15px] leading-[1.6] text-fg outline-none shadow-[inset_0_0_0_1px_var(--color-line-strong)] placeholder:text-fg-3 focus:shadow-[inset_0_0_0_1px_var(--color-fg-4)]" />
      <div className="flex items-center gap-2">
        <span className="hidden items-center gap-1 text-[12px] text-fg-3 pointer-fine:inline-flex"><Kbd>Ctrl</Kbd><Kbd>↵</Kbd> save <Kbd className="ml-1.5">Esc</Kbd> cancel</span>
        <Button variant="ghost" size="sm" className="ml-auto" onClick={onDone}>Cancel</Button>
        <Button variant="primary" size="sm" onClick={save}><Check />Save notes</Button>
      </div>
    </div>
  );
}
