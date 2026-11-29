import { Search, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useStore } from "@/data/store";
import { suggest } from "@/lib/filter";
import { cn } from "@/lib/utils";
import { RegexToggle } from "./RegexToggle";

// The line (docs/design-ground-up-ui.md 4.6): one input, its mode as a chip at its left. This is its Find mode,
// used by every list screen (FilterBar) and by Chats. The text is `q`, which lives in the address (#/all?q=...),
// so Back and reload keep it. Typing narrows the screen after 200 ms; the box never lags behind fast typing
// (the draft is its own state; only changes made elsewhere in the address are shown back to it).
//
//   <FindLine q={f.q} setQ={f.setQ} count="2 of 62" onMove={...} onOpen={...} onWiden={...} />
//
// Keys: Arrows move through the results without leaving the input (`onMove`), Enter opens the focused one
// (`onOpen`, given the text as typed, true when it did), Tab completes a term, or with nothing to complete widens
// to everywhere (`onWiden`), Esc clears, then leaves. `>` typed first switches the line to Do (`onDo`, UI 14).

export function useSuggestData() {
  const { tasks, lists } = useStore();
  return useMemo(() => ({
    lists: lists.map((l) => l.id),
    tags: [...new Set(tasks.filter((t) => !t.archived).flatMap((t) => t.tags).filter((t) => !t.startsWith("model:") && t !== "needs-alex"))].sort(),
  }), [tasks, lists]);
}

export function FindLine({ q, setQ, count, chip = "Find", placeholder, label, terms = true, onMove, onOpen, onWiden, onDo, onClose, inputRef, testid, className, extra }: {
  /** Escape on an empty line: put the line away (the list screens' Find, docs/design-declutter.md). */
  onClose?: () => void;
  q: string; setQ: (q: string, replace?: boolean) => void;
  /** The count at the right ("2 of 62"). */
  count?: ReactNode;
  /** The mode chip's words; an element for a chip that can be removed (Everywhere ×). */
  chip?: ReactNode;
  placeholder?: string; label?: string;
  /** Offer `list:`, `due:` ... completion (not for Chats, which only match words). */
  terms?: boolean;
  onMove?: (dir: 1 | -1) => void;
  onOpen?: (draft: string) => boolean;
  onWiden?: () => void;
  /** `>` typed into the empty line: Do, with what followed it. */
  onDo?: (rest: string) => void;
  inputRef?: { current: HTMLInputElement | null };
  testid?: string;
  className?: string;
  /** More mode buttons, after the regex one (Chats' Claude mode). */
  extra?: ReactNode;
}) {
  const data = useSuggestData();
  const [draft, setDraft] = useState(q);
  const [focus, setFocus] = useState(false);
  const [cur, setCur] = useState(0);
  const sent = useRef(q);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const own = useRef<HTMLInputElement | null>(null);
  const input = (el: HTMLInputElement | null) => { own.current = el; if (inputRef) inputRef.current = el; };
  // The address changed under us (a chip, Back, a link): show it. Our own typing is not echoed back.
  useEffect(() => { if (q !== sent.current) { sent.current = q; setDraft(q); } }, [q]);
  const send = (v: string, now = false) => {
    setDraft(v);
    sent.current = v.trim() ? v : "";
    if (timer.current) clearTimeout(timer.current);
    const go = () => { timer.current = null; setQ(v, true); };
    if (now) go(); else timer.current = setTimeout(go, 200);
  };
  const { from, items } = terms ? suggest(draft, data) : { from: 0, items: [] };
  const list = focus ? items : [];
  const accept = (i: number) => {
    const s = list[i];
    if (!s) return;
    send(draft.slice(0, from) + s.insert + (s.insert.endsWith(":") ? "" : " "), true);
    setCur(0);
    own.current?.focus();
  };
  return (
    <div className={cn("relative", className)} data-testid={testid ?? "find-line"}>
      <label className="flex h-11 items-center gap-2.5 rounded-xl border border-line bg-raised px-3 text-fg-3 focus-within:border-fg-4 focus-within:text-fg-2">
        <span data-testid="find-chip" className="inline-flex h-6 shrink-0 items-center gap-1 rounded-md bg-white/[0.07] px-2 text-[12px] font-semibold text-fg-2"><Search className="size-3.5" />{chip}</span>
        <input ref={input} data-filter-input data-testid="find-input" value={draft} aria-label={label ?? "Find"} role="combobox" aria-expanded={list.length > 0} aria-autocomplete="list"
          type="text" enterKeyHint="search" autoComplete="off" autoCapitalize="off" autoCorrect="off" spellCheck={false}
          placeholder={placeholder ?? "words, #tag, list:house, due:<2w, is:ready"}
          onChange={(e) => {
            const v = e.target.value;
            if (onDo && !draft && v.startsWith(">")) { onDo(v.slice(1).trimStart()); return; }
            send(v); setCur(0);
          }}
          onFocus={() => setFocus(true)} onBlur={() => { setFocus(false); if (timer.current) { clearTimeout(timer.current); setQ(draft, true); } }}
          onKeyDown={(e) => {
            if (list.length && e.key === "ArrowDown") { e.preventDefault(); setCur((cur + 1) % list.length); }
            else if (list.length && e.key === "ArrowUp") { e.preventDefault(); setCur((cur + list.length - 1) % list.length); }
            else if (onMove && e.key === "ArrowDown") { e.preventDefault(); onMove(1); }
            else if (onMove && e.key === "ArrowUp") { e.preventDefault(); onMove(-1); }
            else if (list.length && (e.key === "Tab" || (e.key === "Enter" && cur > 0))) { e.preventDefault(); accept(cur); }
            else if (e.key === "Tab" && !e.shiftKey && onWiden && draft.trim()) { e.preventDefault(); send(draft, true); onWiden(); }
            else if (e.key === "Enter") { e.preventDefault(); send(draft, true); onOpen?.(draft); }
            else if (e.key === "Escape" && (list.length || draft)) { e.stopPropagation(); if (list.length) setFocus(false); else send("", true); }
            else if (e.key === "Escape" && onClose) { e.stopPropagation(); (e.target as HTMLInputElement).blur(); onClose(); }
          }}
          className="h-full min-w-0 flex-1 bg-transparent text-[15px] text-fg outline-none placeholder:text-fg-3" />
        {count !== undefined && count !== null && <span data-testid="find-count" className="shrink-0 text-[12.5px] tabular-nums text-fg-3">{count}</span>}
        <RegexToggle q={draft} setQ={(v) => send(v, true)} input={own} />
        {extra}
        {draft && <button type="button" onClick={() => { send("", true); own.current?.focus(); }} aria-label="Clear" className="grid size-8 place-items-center rounded-md hover:text-fg"><X className="size-4" /></button>}
      </label>
      {list.length > 0 && (
        <ul role="listbox" data-testid="filter-suggest" className="absolute inset-x-0 top-12 z-30 overflow-hidden rounded-xl border border-line-strong bg-overlay py-1 shadow-xl">
          {list.map((s, i) => (
            <li key={s.insert} role="option" aria-selected={i === cur} onMouseDown={(e) => { e.preventDefault(); accept(i); }} onMouseEnter={() => setCur(i)}
              className={cn("flex cursor-pointer items-baseline gap-3 px-3.5 py-1.5 text-[14px]", i === cur ? "bg-white/[0.08] text-fg" : "text-fg-2")}>
              <span className="font-medium">{s.label}</span>{s.hint && <span className="text-[12.5px] text-fg-3">{s.hint}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
