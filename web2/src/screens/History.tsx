// History (#/history, todo 0m5c; UI 17): the `history` view record (filter `kind:change by:me`, group: day, newest
// first) listed by the item engine (lib/items.ts) and drawn by the row (components/Row.tsx ItemRow). Each row is one
// change from GET /api/history; its button is named by the inverse of the verb the change was (verbs.ts undoName)
// and reverts that one change through the server, however far back it is, leaving later
// changes to other fields alone; a swipe left on the row does the same (MTD-4nvrc3). An undone row stays, struck through. Find is the shared line (FilterBar): words,
// /regex/, created:<days>; the Mine / Claude's / Everyone chips are a typed `by:` over the record's. What is typed
// also goes to the server (`q`, MTD-2plvgl), which finds over the whole log rather than the pages fetched here.
import { Archive, ArrowDownUp, Check, CirclePlus, CloudOff, Eye, Flag, Moon, PenLine, Sparkle, Undo2, type LucideIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { ItemRow, RowGroup, SectionHeader } from "@/components/Row";
import { OlderSays } from "@/components/Thread";
import { Chip, FilterBar, useFilter } from "@/components/FilterBar";
import { get } from "@/data/api";
import { useStore } from "@/data/store";
import type { HistoryRow } from "@/data/types";
import { ago, dayOf, friendlyDay, isoTime, shortDate } from "@/lib/dates";
import { evaluateItems, itemTerms, type Item } from "@/lib/items";
import { parse, termsToString } from "@/lib/query";
import { cn, plural } from "@/lib/utils";
import { undoName } from "@/verbs";
import { MINE, SOURCE } from "@/lib/sources";
import { verbIcon } from "@/components/verbIcons";
import { useUI } from "@/ui-state";
import { useView } from "./ViewScreen";
import { ScreenHeader } from "./ScreenHeader";

const PAGE = 100;
/** How long typing rests before the find goes to the server (a search reads the whole log, ~0.3 s). */
const FIND_WAIT = 300;


/** The change's glyph: its verb's icon (components/verbIcons.tsx), with the few changes that have no verb icon. */
function icon(r: HistoryRow): LucideIcon {
  if (r.verb === "add") return r.text.startsWith("Given to Claude") ? Sparkle : CirclePlus;
  if (r.verb === "takeback") return Sparkle;
  if (r.verb === "unarchive") return Archive;
  if (r.verb === "unhide") return Eye;
  if (r.verb === "reorder") return ArrowDownUp;
  if (r.verb === "notes" || r.verb === "edit") return PenLine;
  if (r.verb) return verbIcon(r.verb);
  // a server from before UI 17 (no `verb`)
  if (r.text.startsWith("Given to Claude")) return Sparkle;
  if (r.op === "done") return Check;
  if (r.op === "snooze") return Moon;
  if (r.op === "archive" || r.op === "unarchive") return Archive;
  if (r.op === "move") return ArrowDownUp;
  if (r.op === "add") return CirclePlus;
  if (/^(Important|Someday|Normal priority)/.test(r.text)) return Flag;
  return PenLine;
}

type Change = Item & { row: HistoryRow };
const asItem = (r: HistoryRow): Change => ({
  kind: "change", id: r.id, title: r.title || r.text, words: `${r.text} ${SOURCE[r.source] ?? r.source} ${r.detail ?? ""}`, time: r.time,
  by: r.by ?? (MINE.includes(r.source) ? "me" : "claude"), row: r,
});

/** The by: chips: a typed `by:` over the record's `by:me`. */
const BY_CHIPS = [
  { label: "Mine", value: "me" },
  { label: "Claude’s", value: "claude" },
  { label: "Everyone", value: "me,claude" },
] as const;

function ChangeRow({ c, now, onUndo, busy }: { c: Change; now: string; onUndo: () => void; busy: boolean }) {
  const ui = useUI();
  const { task, readOnly } = useStore();
  const r = c.row;
  const Icon = icon(r);
  const t = r.task ? task(r.task) : undefined;
  const [what, ...rest] = r.text.split(" · ");
  const name = undoName(r.verb, r.op);
  const btn = "inline-flex h-10 shrink-0 items-center rounded-xl px-2.5 text-[13.5px] font-medium hover:bg-white/[0.06] disabled:opacity-50 max-sm:px-2";
  const row = (
    <ItemRow kind="change" id={r.id} testid="history-row" data={{ event: r.id, undone: r.undone, verb: r.verb }}
      glyph={<span className={cn("grid size-8 place-items-center rounded-full bg-well [&_svg]:!size-4", r.undone ? "text-fg-4" : "text-fg-2")}><Icon /></span>}
      title={<><span className={r.undone ? undefined : "font-medium"}>{what}</span>{rest.length > 0 && <>{" "}<span className={r.undone ? undefined : "text-fg-2"}>{rest.join(", ")}</span></>}</>}
      second={<span className="truncate">{SOURCE[r.source] ?? r.source}{r.undone ? " " : ""}{r.undone && <span className="ml-1">Undone</span>}</span>}
      when={ago(r.time, now)} dim={r.undone} strike={r.undone}
      onOpen={t ? () => ui.open(t.id) : undefined}
      // A swipe left is the button (MTD-4nvrc3): the same inverse, by the same name.
      swipeLeft={r.undoable && !readOnly && !busy ? { label: name, icon: <Undo2 />, act: onUndo } : null}
      buttons={<>
        {r.undoable && r.op === "snooze" && t && t.status === "open" && !t.archived && (
          <button type="button" data-write disabled={readOnly || busy} onClick={() => ui.setSnoozeFor(t.id)} className={cn(btn, "text-fg-2 hover:text-fg")}>
            Pick a day
          </button>
        )}
        {r.undoable && (
          <button type="button" data-write data-testid="history-undo" disabled={readOnly || busy} onClick={onUndo} aria-label={`${name}: ${r.text}`} title={name}
            className={cn(btn, "max-w-[11rem] gap-1.5 font-semibold text-fg-2 hover:text-fg")}>
            <Undo2 className="size-4 shrink-0" /><span className="truncate">{name}</span>
          </button>
        )}
      </>} />
  );
  if (!r.detail) return row;
  // The long text the change carries, by the brief rule (UI 17b): every entry is an older piece, so it is its gist
  // line, opening to its brief on a tap.
  return (
    <div className="min-w-0">
      {row}
      <div className="bg-raised pb-1.5 pl-[52px] pr-3 pointer-fine:pl-[44px]" data-testid="history-detail">
        <OlderSays text={r.detail} about={t?.id} />
      </div>
    </div>
  );
}

export function History() {
  const { version, conn, now: storeNow, revertEvent } = useStore();
  let now = storeNow;
  const ui = useUI();
  const phone = ui.layout === "phone";
  const view = useView("history");
  const f = useFilter();
  const [limit, setLimit] = useState(PAGE);
  const [data, setData] = useState<{ events: HistoryRow[]; more: boolean; matched?: number } | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  // Who the view asks for (the record's by:, or the typed one over it): the server narrows to it, so a page of 100
  // is 100 of the right changes. Everyone (by:me,claude, or no by:) asks for all.
  const terms = useMemo(() => itemTerms(view?.query ?? "kind:change", f.terms), [view?.query, f.terms]);
  const byTerm = terms.find((t) => t.key === "by" && !t.neg);
  const by = byTerm && byTerm.values.length === 1 ? byTerm.values[0].toLowerCase() : "";
  // The typed words besides by: (sent as by= above) go to the server once typing rests: it searches every change,
  // not just the pages held here. The app still filters what came back, so the list answers each keystroke.
  const typed = useMemo(() => termsToString(f.terms.filter((t) => t.key !== "by")), [f.terms]);
  const [find, setFind] = useState(typed);
  useEffect(() => {
    if (typed === find) return;
    const h = setTimeout(() => setFind(typed), typed ? FIND_WAIT : 0);
    return () => clearTimeout(h);
  }, [typed, find]);
  useEffect(() => { setLimit(PAGE); }, [by, find]);

  // Fetched again whenever the list changes (a write from anywhere, including this screen's buttons).
  useEffect(() => {
    if (conn === "offline" || conn === "login") return;
    let live = true;
    get<{ events: HistoryRow[]; more: boolean; matched?: number }>(`/history?limit=${limit}${by ? `&by=${by}` : ""}${find ? `&q=${encodeURIComponent(find)}` : ""}`)
      // The server's stamps carry its UTC offset; the screen works in this device's clock.
      .then((d) => { if (live) { setData({ ...d, events: d.events.map((e) => ({ ...e, time: isoTime(new Date(e.time)) })) }); setFailed(false); } })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [version, by, find, limit, conn, reload]);

  // The row is struck through the moment the server says yes, so a second tap can't hit an undo
  // already made; a refusal fetches the list again (it may have been undone elsewhere).
  const undo = async (id: string) => {
    if (busy) return;
    setBusy(id);
    try {
      const ok = await revertEvent(id);
      if (ok) setData((d) => d && { ...d, events: d.events.map((e) => (e.id === id ? { ...e, undoable: false, undone: true } : e)) });
      else setReload((n) => n + 1);
    } finally { setBusy(null); }
  };

  // "Today" and "n min ago" go by this device's clock, but never put a change in the future (skewed clocks).
  const newest = data?.events[0]?.time;
  if (newest && newest > now) now = newest;
  const items = useMemo(() => (data?.events ?? []).map(asItem), [data]);
  const rec = view ?? { slug: "history", name: "History", query: "kind:change by:me", group: "day", sections: [] };
  const r = useMemo(() => evaluateItems(rec, items, { typed: f.terms, today: dayOf(now) }), [rec, items, f.terms, now]);   // eslint-disable-line react-hooks/exhaustive-deps
  const unfiltered = useMemo(() => evaluateItems(rec, items, { typed: f.terms.filter((t) => t.key === "by"), today: dayOf(now) }).total, [rec, items, f.terms, now]);   // eslint-disable-line react-hooks/exhaustive-deps
  // No task rows here: the line's arrows and Enter have nothing to step through, and the detail's "i of n" is not History's.
  ui.visibleIds.current = [];
  ui.listCtx.current = null;

  const setBy = (value: string) => {
    const rest = parse(f.q).filter((t) => t.key !== "by");
    const own = parse(rec.query).find((t) => t.key === "by" && !t.neg)?.values.join(",") ?? "";
    f.setQ(termsToString(value === own ? rest : [...rest, ...parse(`by:${value}`)]), true);
  };
  const byNow = byTerm?.values.map((v) => v.toLowerCase()).sort().join(",") ?? "claude,me";
  const chips = BY_CHIPS.map((c) => (
    <Chip key={c.value} on={byNow === c.value.split(",").sort().join(",")} onClick={() => setBy(c.value)} data-testid={`history-by-${c.value.replace(",", "-")}`}>{c.label}</Chip>
  ));
  // A server-side find knows how many match in the whole log; what is held here is the first page of them.
  const found = find && find === typed && data?.matched !== undefined ? Math.max(data.matched, r.total) : undefined;
  const count = plural(found ?? r.total, "change");

  return (
    <div className={cn("mx-auto w-full", phone ? "px-(--pad-x)" : "max-w-(--content-max) px-(--pad-x)")}>
      <ScreenHeader oneLine title="History" sub={data ? count : undefined} />
      <FilterBar f={f} count={found ?? r.total} total={found !== undefined ? undefined : unfiltered} noun="changes" lead={chips} fixed quiet className="mb-3" />
      {(conn === "offline" || failed) && !data ? (
        <div className="flex flex-col items-center gap-2 px-6 py-16 text-center text-fg-3"><CloudOff className="size-6" /><div className="text-[15px] text-fg-2">History needs the server</div><div className="text-[13px]">It will list your changes once you are back online.</div></div>
      ) : !data ? (
        <div className="grid grid-cols-1 gap-3" aria-busy="true" aria-label="Loading">{[0, 1, 2].map((i) => <div key={i} className="h-16 animate-pulse rounded-md bg-well" />)}</div>
      ) : !r.sections.length ? (
        <div className="px-6 py-16 text-center text-[15px] text-fg-3" data-testid="history-empty">
          {items.length ? "No change matches." : byNow === "me" ? "You haven't changed anything yet." : "Nothing has changed yet."}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5">
          {r.sections.map((s) => (
            <section key={s.name} data-section={s.slug}>
              <SectionHeader title={friendlyDay(s.name, now)} sub={friendlyDay(s.name, now) === shortDate(s.name, now) ? undefined : shortDate(s.name, now)} />
              <RowGroup>{s.shown.map((c) => <ChangeRow key={c.id} c={c} now={now} busy={busy === c.id} onUndo={() => void undo(c.id)} />)}</RowGroup>
            </section>
          ))}
          {data.more && limit < 500 && (
            <button type="button" onClick={() => setLimit((n) => n + PAGE)} className="h-12 rounded-xl text-[14px] text-fg-3 hover:text-fg">Show older</button>
          )}
        </div>
      )}
    </div>
  );
}
