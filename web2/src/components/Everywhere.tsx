// "Everywhere": what the find line widens to (Tab, or `in=all` in the address; docs/design-ground-up-ui.md 4.6).
// Every task, open, done or archived, by its title, notes, tags, what Claude reported back, what was typed when
// it was captured, its parent and its list; chats; and every Pebble ticket by its title, description and
// comments. The matching is data/search.ts; the text is lib/find.ts. This was the Search screen (todo b2tb).
import { Archive, Check, FolderGit2, Plus } from "lucide-react";
import { useDeferredValue, useEffect, useMemo, useState, type ReactNode } from "react";
import { TicketRow } from "@/components/Pebble";
import { RowGroup, SectionHeader, Row } from "@/components/Row";
import { usePebble } from "@/data/pebble";
import { marks, search, words, type Snippet, type TaskHit } from "@/data/search";
import { useStore } from "@/data/store";
import { dayOf } from "@/lib/dates";
import { splitFind } from "@/lib/find";
import { bump, frecency } from "@/lib/frecency";
import { badRegex, Ctx, parse, select } from "@/lib/query";
import { useFrecency } from "@/lib/use-frecency";
import { cn } from "@/lib/utils";
import { ChatRows } from "@/screens/Chat";
import { useUI } from "@/ui-state";

const LIMIT = 25; // rows per group until "Show all"

/** The find's results over everything, for the text `q` (words, #tags and key terms). */
export function useEverywhere(q: string, enabled = true) {
  const { tasks, now, folders } = useStore();
  const { view } = usePebble();
  const dq = useDeferredValue(enabled ? q : "");
  const split = useMemo(() => splitFind(dq), [dq]);
  // Key terms (list:house, due:<2w, is:ready ...) are hard limits; words and #tags are searched as before.
  const keep = useMemo(() => {
    if (!split.limits.length) return null;
    const ctx = new Ctx(tasks, dayOf(now), undefined, { projects: folders });
    const status = split.limits.some((t) => t.key === "is" && ["open", "done", "any", "archived"].some((s) => t.values.includes(s)));
    const some = (extra: string) => select([...split.limits, ...parse(extra)], ctx);
    return status ? select(split.limits, ctx) : new Set([...some("is:any"), ...some("is:archived")]);
  }, [split, tasks, now, folders]);
  const ws = useMemo(() => words(split.words), [split]);
  const fr = useFrecency();
  const res = useMemo(
    () => (dq.trim() ? search(tasks, view?.projects ?? [], split.words, (k) => frecency(k), keep) : null),
    [tasks, view, split, keep, fr, dq],
  );
  return { res, ws, dq };
}

/** The words found outside the title: "Notes  …the words, marked…". */
function SnippetLine({ s, ws, onClick, className }: { s: Snippet; ws: string[]; onClick?: () => void; className?: string }) {
  return (
    <div onClick={onClick} data-testid="search-snippet"
      className={cn("-mt-1 truncate bg-raised pb-2 pr-4 text-[13px] leading-[18px] text-fg-3", onClick && "cursor-pointer", className)}>
      <span className="mr-1.5 text-[12px] font-semibold text-fg-4">{s.label}</span>
      {marks(s.text, ws).map((m, i) => (m.hit ? <mark key={i} className="rounded-[3px] bg-white/[0.1] px-px text-fg">{m.text}</mark> : <span key={i}>{m.text}</span>))}
    </div>
  );
}

function ShowAll({ n, onClick }: { n: number; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="flex h-11 w-full items-center px-4 text-[13.5px] text-fg-3 hover:text-fg">
      Show all {n}
    </button>
  );
}

function Group({ id, title, icon, hits, all, more, ws }: { id: string; title: string; icon?: ReactNode; hits: TaskHit[]; all: boolean; more: () => void; ws: string[] }) {
  const ui = useUI();
  const pad = ui.layout === "phone" ? "pl-[57px]" : ui.layout === "desktop" ? "pl-[46px]" : "pl-[62px]";
  if (!hits.length) return null;
  const shown = all ? hits : hits.slice(0, LIMIT);
  return (
    <section data-search-group={id}>
      <SectionHeader title={title} count={hits.length} right={icon && <span className="mb-0.5 text-fg-4 [&_svg]:size-4">{icon}</span>} />
      <RowGroup>
        {shown.map((h) => (
          <div key={h.task.id}>
            <Row task={h.task} lines={3} />
            {h.snippet && <SnippetLine s={h.snippet} ws={ws} className={pad} onClick={() => ui.open(h.task.id)} />}
          </div>
        ))}
        {shown.length < hits.length && <ShowAll n={hits.length} onClick={more} />}
      </RowGroup>
    </section>
  );
}

export function Everywhere({ q, onAdd }: { q: string; onAdd?: (text: string) => void }) {
  const ui = useUI();
  const { res, ws, dq } = useEverywhere(q);
  // Opening a result counts toward its frecency, so it ranks higher next time.
  const opened = ui.route.task;
  useEffect(() => {
    if (res && opened && [res.open, res.done, res.archived].some((g) => g.some((h) => h.task.id === opened))) bump(`task:${opened}`);
  }, [opened]); // eslint-disable-line react-hooks/exhaustive-deps
  const [all, setAll] = useState<Set<string>>(new Set());
  useEffect(() => setAll(new Set()), [dq]);
  const more = (g: string) => () => setAll((s) => new Set([...s, g]));

  const taskGroups = res ? [
    { id: "open", title: "Tasks", hits: res.open },
    { id: "done", title: "Done", icon: <Check />, hits: res.done },
    { id: "archived", title: "Archived", icon: <Archive />, hits: res.archived },
  ] : [];
  const shownIds = (g: { id: string; hits: TaskHit[] }) => (all.has(g.id) ? g.hits : g.hits.slice(0, LIMIT)).map((h) => h.task.id);
  const tickets = res ? (all.has("tickets") ? res.tickets : res.tickets.slice(0, LIMIT)) : [];
  ui.visibleIds.current = taskGroups.flatMap(shownIds);
  ui.listCtx.current = { screen: ui.route.screen, title: "Everywhere", sections: [
    ...taskGroups.map((g) => ({ name: g.title === "Tasks" ? "" : g.title, ids: shownIds(g) })),
    ...(tickets.length ? [{ name: "Pebble tickets", ids: tickets.map((h) => `${h.project.key}:${h.ticket.id}`) }] : []),
  ] };
  const total = res ? taskGroups.reduce((n, g) => n + g.hits.length, 0) + res.chats.length + res.tickets.length : 0;
  const bad = badRegex(dq);

  if (!dq.trim()) {
    return (
      <div data-testid="everywhere" className="rounded-xl border border-dashed border-line-strong px-5 py-6 text-[14px] leading-[22px] text-fg-3">
        <p>Finds a word anywhere: titles, notes, #tags, what Claude reported back, what you typed when you added it, the task it sits under and its list.
          Done and archived tasks are found too, chats (they open in the chat), and the open Pebble tickets of every project.</p>
        <p className="mt-2">Every word has to match, as typed or by its letters in order in a title (“dntst” finds “dentist”). <span className="font-mono text-[13px] text-fg-2">#tag</span> matches tags only.</p>
        <p className="mt-2">Start with <span className="font-mono text-[13px] text-fg-2">/</span> for a regular expression, case ignored: <span className="font-mono text-[13px] text-fg-2">/clean (toilet|sink)s?/</span>; the <span className="font-mono text-[13px] text-fg-2">.*</span> button switches.</p>
      </div>
    );
  }
  return (
    <div className="grid grid-cols-1 gap-6" data-testid="everywhere">
      <p className="-mb-3 text-[13px] text-fg-3" data-testid="everywhere-count">
        {bad ? `Bad regex: ${bad}` : total ? [
          res!.open.length && `${res!.open.length} open`, res!.done.length && `${res!.done.length} done`,
          res!.archived.length && `${res!.archived.length} archived`, res!.chats.length && `${res!.chats.length} ${res!.chats.length === 1 ? "chat" : "chats"}`,
          res!.tickets.length && `${res!.tickets.length} ${res!.tickets.length === 1 ? "ticket" : "tickets"}`,
        ].filter(Boolean).join(", ") + " everywhere" : "Nothing found everywhere"}
      </p>
      {taskGroups.map((g) => <Group key={g.id} {...g} all={all.has(g.id)} more={more(g.id)} ws={ws} />)}
      {res && res.chats.length > 0 && (
        <section data-search-group="chats">
          <SectionHeader title="Chats" count={res.chats.length} tone="claude" />
          <ChatRows hits={res.chats.map((h) => ({ task: h.task, line: h.snippet ? `${h.snippet.label}: ${h.snippet.text}` : undefined }))} limit={all.has("chats") ? undefined : LIMIT} />
          {!all.has("chats") && res.chats.length > LIMIT && <RowGroup><ShowAll n={res.chats.length} onClick={more("chats")} /></RowGroup>}
        </section>
      )}
      {res && res.tickets.length > 0 && (
        <section data-search-group="tickets">
          <SectionHeader title="Pebble tickets" count={res.tickets.length} right={<FolderGit2 className="mb-0.5 size-4 text-fg-4" />} />
          <RowGroup>
            {tickets.map((h) => (
              <div key={`${h.project.key}:${h.ticket.id}`} onClickCapture={() => bump(`ticket:${h.ticket.id}`)}>
                <TicketRow p={h.project} t={h.ticket} />
                <SnippetLine s={h.snippet ?? { label: "Project", text: h.project.name }} ws={ws} className="pl-[52px]" />
              </div>
            ))}
            {tickets.length < res!.tickets.length && <ShowAll n={res!.tickets.length} onClick={more("tickets")} />}
          </RowGroup>
        </section>
      )}
      {!total && !bad && (
        <div data-testid="everywhere-empty" className="grid justify-items-center gap-3 rounded-xl border border-dashed border-line-strong px-4 py-8 text-center text-[14px] text-fg-3">
          <span>Nothing has all of “{dq.trim()}”.</span>
          {onAdd && (
            <button type="button" data-testid="find-add" onClick={() => onAdd(q.trim())}
              className="inline-flex h-9 items-center gap-1.5 rounded-full border border-line-strong px-3.5 text-[13.5px] text-fg-2 hover:text-fg pointer-coarse:h-10">
              <Plus className="size-4" />Add as a task
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** How many results lie beyond the open view, by kind, for the "Everywhere: 4 more" line; `inView`: the ids the view shows. */
export function moreCount(res: ReturnType<typeof useEverywhere>["res"], inView: Set<string>): { n: number; kinds: string[] } {
  if (!res) return { n: 0, kinds: [] };
  const parts: [string, number][] = [
    ["other open", res.open.filter((h) => !inView.has(h.task.id)).length],
    ["done", res.done.length], ["archived", res.archived.length], ["chats", res.chats.length], ["tickets", res.tickets.length],
  ];
  const on = parts.filter(([, n]) => n > 0);
  return { n: on.reduce((s, [, n]) => s + n, 0), kinds: on.map(([k]) => k) };
}
