// Chat with Claude (docs/chat.md): #/chat (a new chat; ?about=<task> from a task; ?text=<words> already in the box, d/chat/<words>), #/chat?c=<id> (a chat).
// A chat is a task with `chat` set. Alex's first message is its notes, later ones are `message` steps;
// Claude's top-level `text` steps are the answers, tool calls between them are not shown.
import { Archive, ChevronDown, EyeOff, Folder, MessageCircle, Sparkles } from "lucide-react";
import { FindLine } from "@/components/FindLine";
import { FilterBar, useFilter, type Quick } from "@/components/FilterBar";
import { matchItem, type Item } from "@/lib/items";
import type { Term } from "@/lib/query";
import { sortRows, type SortKey } from "@/lib/sort";
import { useSort } from "@/lib/use-sort";
import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { enc, get, request } from "@/data/api";
import { aiHits, allChats, localMatches, mergeServer, type ChatHit, type ServerHit, type ServerReply } from "@/data/chatsearch";
import { fuzzyPositions, markRuns } from "@/lib/fuzzy";
import { isRegexQuery } from "@/lib/regex";
import { usePebble, usePebbleMaybe } from "@/data/pebble";
import { openChats } from "@/data/selectors";
import { useStore } from "@/data/store";
import type { ChatView, Task } from "@/data/types";
import { chatProject, chatProjectOf } from "@/data/lists";
import { viewParam } from "@/components/ChatAbout";
import { shortPath } from "@/components/Activity";
import { AttachTools, filesOnly, StagedFiles, useChatFiles } from "@/components/ChatAttach";
import { pickedProject } from "@/components/ProjectPicker";
import { Pill } from "@/components/badges";
import { ReplyBox } from "@/components/ReplyBox";
import { RowGroup } from "@/components/Row";
import { Button } from "@/components/ui/button";
import { isIncognito, KEEP_CHOICES, parseKeep } from "@/data/incognito";
import { useKeepPref } from "@/lib/prefs";
import { ago } from "@/lib/dates";
import { go, setParam } from "@/lib/router";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { Composer, dropRing, Header } from "./ChatPage";
import { ScreenHeader } from "./ScreenHeader";

/** Chat rows: open chats newest first, or search hits with the line under each (a snippet or Claude's why). */
export function ChatRows({ chats, hits, limit, q }: { chats?: Task[]; hits?: ChatHit<Task>[]; limit?: number; q?: string }) {
  const { now, folders } = useStore();
  const billed = usePebbleMaybe()?.view?.billed;
  const rows = (hits ?? (chats ?? []).map((task) => ({ task }) as ChatHit<Task>)).slice(0, limit);
  return (
    <RowGroup>
      {rows.map(({ task: c, line, who }) => {
        const proj = chatProjectOf(c, folders, billed);
        return (
        <button key={c.id} type="button" onClick={() => go("claude", c.id)} data-testid="chat-row"
          className="flex min-h-14 w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-white/[0.03] active:bg-white/[0.06]">
          {isIncognito(c) ? <EyeOff className="size-[18px] shrink-0 text-fg-3" aria-label="Incognito" /> : <MessageCircle className={cn("size-[18px] shrink-0", c.archived ? "text-fg-3" : "text-claude")} />}
          <span className="min-w-0 flex-1">
            <span className="line-clamp-2 break-words text-[15px] text-fg">{q ? <Marked text={c.title} q={q} /> : c.title}</span>
            <span className="flex min-w-0 items-center gap-3 text-[13px] text-fg-3">
              <span className="shrink-0 text-[12.5px] tnum" data-testid="chat-row-date">{ago(c.created, now)}</span>
                {proj && <span className={cn("inline-flex min-w-0 max-w-[60%] items-center gap-1", proj.guess && "italic")} data-testid="chat-row-project" data-guess={proj.guess || undefined}
                  title={proj.guess ? "Worked out from what the chat worked on (it runs in a scratch folder)" : undefined}><Folder className="size-3.5 shrink-0" /><span className="truncate pr-0.5">{proj.label}</span></span>}
                {line && <span className="min-w-0 truncate" data-testid="chat-row-line">{who === "alex" ? "You: " : who === "claude" && q ? "Claude: " : null}{q ? <Marked text={line} q={q} /> : line}</span>}
            </span>
          </span>
          {isIncognito(c) && <span data-testid="chat-row-incognito"><Pill icon={<EyeOff />}>Incognito</Pill></span>}
          {c.archived && <span data-testid="chat-row-archived"><Pill icon={<Archive />}>Archived</Pill></span>}
        </button>
        );
      })}
    </RowGroup>
  );
}

function Marked({ text, q }: { text: string; q: string }) {
  return <>{markRuns(text, fuzzyPositions(q, text)).map((r, i) => r.hit ? <mark key={i} className="bg-transparent font-semibold text-accent">{r.text}</mark> : r.text)}</>;
}

/** A chat as an item (lib/items.ts), for the find line's terms: is:archived, project:, created:. */
function chatItem(c: Task, folders: Parameters<typeof chatProject>[1], billed?: Record<string, string>): Item {
  return { kind: "chat", id: c.id, title: c.title, time: c.created, project: chatProject(c, folders, billed) ?? undefined, archived: !!c.archived, open: !c.archived };
}

/** The Chats screen's header sort (MTD-i3hy0d): its own order is the latest message first. */
export const CHAT_SORT = { screen: "chat", fields: ["created", "modified", "title"] as SortKey[], defaultLabel: "Latest message" };
const CHAT_QUICK: Quick[] = [{ label: "Archived", raw: "is:archived", drop: ["is:any"] }, { label: "Archived too", raw: "is:any", drop: ["is:archived"] }];
/** The find line's words (what the chat search reads) and the rest (item terms). */
const isWord = (t: Term) => !t.neg && (t.key === "text" || t.key === "regex");

type AiState = { q: string; busy: boolean; hits?: ChatHit<Task>[]; error?: string };

/** The Claude mode button on the chats find line (todo 3wrp): on, a fast Claude finds the chats as he types. */
function ClaudeToggle({ on, set }: { on: boolean; set: (on: boolean) => void }) {
  return (
    <button type="button" data-testid="chat-claude-toggle" aria-pressed={on} aria-label="Find with Claude"
      title={on ? "Claude finds the chats as you type. Press for word matches" : "Find with Claude: describe the chat, a fast Claude picks it (about a second)"}
      onMouseDown={(e) => e.preventDefault()} onClick={() => set(!on)}
      className={cn("grid h-7 shrink-0 place-items-center rounded-md px-1.5", on ? "bg-accent/20 text-accent" : "text-fg-4 hover:text-fg-2")}>
      <Sparkles className="size-4" />
    </button>
  );
}

/** Recent chats with a search box over every chat (todo 3g78, data/chatsearch.ts): fuzzy titles and first
 *  messages at once, then the server's matches anywhere in the conversation; "Ask Claude" for the rest.
 *  Claude mode (todo 3wrp, the sparkles button, #/chat?by=claude): a fast Claude (?ai=quick, about 1 s) picks
 *  the chats as he types; "Look deeper" is the slower Ask Claude that reads the conversations. */
export function ChatSearch({ tasks, open: openAll, showEmpty }: { tasks: Task[]; open: Task[]; showEmpty?: boolean }) {
  const { task, folders } = useStore();
  const billed = usePebbleMaybe()?.view?.billed;
  const ui = useUI();
  // The find line's text is in the address (#/chat?q=...), like every list's; Claude mode too (by=claude).
  // Its words go to the chat search; its terms (is:archived, project:, created:) filter what is shown (MTD-i3hy0d).
  const f = useFilter();
  const params = ui.route.params;
  const q = f.q;
  const claudeMode = params.get("by") === "claude";
  const setQ = f.setQ;
  const words = useMemo(() => f.terms.filter(isWord).map((t) => t.raw).join(" "), [f.terms]);
  const rest = useMemo(() => f.terms.filter((t) => !isWord(t)), [f.terms]);
  const keep = (c: Task) => matchItem(rest, chatItem(c, folders, billed), f.today);
  const sort = useSort(CHAT_SORT.screen);
  const dq = useDeferredValue(words).trim();
  const all = useMemo(() => allChats(tasks), [tasks]);
  // No words: the open chats (every chat with is:archived or is:any), the terms applied, in the header's order.
  const wide = rest.some((t) => t.key === "is" && !t.neg && t.values.some((v) => ["archived", "any"].includes(v.toLowerCase())));
  const open = useMemo(() => sortRows((wide ? all : openAll).filter(keep), (c) => c, sort, tasks), [wide, all, openAll, rest, folders, sort, tasks]); // eslint-disable-line react-hooks/exhaustive-deps
  const local = useMemo(() => (dq ? localMatches(all, dq) : []), [all, dq]);
  const [server, setServer] = useState<{ q: string; hits: ServerHit[] } | null>(null);
  const [ai, setAi] = useState<AiState | null>(null);
  const [quick, setQuick] = useState<{ q: string; busy: boolean; hits?: ServerHit[]; error?: string } | null>(null);
  const quickCache = useRef(new Map<string, ServerHit[]>());
  const quickOn = claudeMode && !!dq && !isRegexQuery(dq);
  useEffect(() => {
    if (!dq) return;
    let live = true;
    const timer = setTimeout(() => {
      get<ServerReply>(`/chats/search?q=${enc(dq)}`).then((r) => { if (live) setServer({ q: dq, hits: r.results }); }).catch(() => {});
    }, 200);
    return () => { live = false; clearTimeout(timer); };
  }, [dq]);
  // Claude mode on: have the server start a Claude process now, so the first search doesn't wait for it.
  useEffect(() => { if (claudeMode) get<ServerReply>("/chats/search?q=&ai=quick").catch(() => {}); }, [claudeMode]);
  useEffect(() => {
    if (!quickOn) return;
    const cached = quickCache.current.get(dq);
    if (cached) { setQuick({ q: dq, busy: false, hits: cached }); return; }
    let live = true;
    setQuick((p) => ({ q: dq, busy: true, hits: p?.hits }));
    const timer = setTimeout(() => {
      request<ServerReply>("GET", `/chats/search?q=${enc(dq)}&ai=quick`, { timeoutMs: 45000 })
        .then((r) => { const h = r.data?.results ?? []; quickCache.current.set(dq, h); if (live) setQuick({ q: dq, busy: false, hits: h }); })
        .catch((e) => { if (live) setQuick({ q: dq, busy: false, error: e instanceof Error ? e.message : String(e) }); });
    }, 300);
    return () => { live = false; clearTimeout(timer); };
  }, [dq, quickOn]);
  const hits = useMemo(() => (server?.q === dq ? mergeServer(local, server.hits, task) : local).filter((h) => keep(h.task)), [local, server, dq, task, rest, folders]); // eslint-disable-line react-hooks/exhaustive-deps
  const quickHits = useMemo(() => (quick?.hits ? aiHits(quick.hits, task).filter((h) => keep(h.task)) : null), [quick, task, rest, folders]); // eslint-disable-line react-hooks/exhaustive-deps
  const askClaude = async () => {
    const question = words.trim();
    if (!question) return;
    setAi({ q: question, busy: true });
    try {
      const r = (await request<ServerReply>("GET", `/chats/search?q=${enc(question)}&ai=1`, { timeoutMs: 150000 })).data;
      setAi((a) => (a?.q === question ? { q: question, busy: false, hits: aiHits(r?.results ?? [], task) } : a));
    } catch (e) {
      setAi((a) => (a?.q === question ? { q: question, busy: false, error: e instanceof Error ? e.message : String(e) } : a));
    }
  };
  if (!all.length) return !showEmpty ? null : <p className="rounded-xl border border-dashed border-line-strong px-5 py-8 text-center text-[13.5px] text-fg-3" data-testid="no-chats">No chats yet. Say something below to start one.</p>;
  const showAi = ai && ai.q === words.trim();
  // What the rows show in Claude mode: its answer for this text; while it thinks, its last answer, else word matches.
  const shown = showAi ? ai.hits ?? [] : quickOn ? quickHits ?? hits : hits;
  const quickLabel = !quick || quick.busy ? "Claude is looking…" : quick.error ? ""
    : quickHits?.length ? `Claude found ${quickHits.length}` : "Claude found nothing";
  return (
    <section data-testid="recent-chats" className="grid min-w-0 grid-cols-1 gap-2">
      {(ui.findOpen || !!q.trim() || claudeMode) && <FindLine q={q} setQ={setQ} terms={false} chip="Find" label="Find chats" testid="chat-find" inputRef={ui.searchRef} onClose={ui.closeFind}
        placeholder={claudeMode ? "Describe the chat you want" : "Find in your chats"}
        extra={<ClaudeToggle on={claudeMode} set={(on) => setParam("by", on ? "claude" : null, true)} />}
        count={words.trim() ? (shown.length ? `${shown.length}` : undefined) : undefined}
        onOpen={() => { const first = !words.trim() ? open[0] : shown[0]?.task; if (!first) return false; go("claude", first.id); return true; }} />}
      <FilterBar f={f} count={words.trim() ? shown.length : open.length} total={rest.length && !words.trim() ? openAll.length : undefined} noun="chats"
        quick={CHAT_QUICK} items ownLine quiet sort={CHAT_SORT} />
      {!words.trim() ? (
        open.length > 0 ? <ChatRows chats={open} limit={50} />
          : rest.length > 0 && <p className="px-1 text-[13.5px] text-fg-3" data-testid="filter-empty">No chat matches the filter.</p>
      ) : (
        <>
          <div className="flex items-center gap-2 px-1 pt-1">
            <span className="flex-1 text-[13px] font-medium text-fg-3" data-testid="chat-search-count">
              {showAi ? (ai.busy ? "Claude is reading your chats…" : ai.error ? "" : ai.hits?.length ? `Claude found ${ai.hits.length}` : "Claude found nothing")
                : quickOn ? quickLabel
                : hits.length ? `${hits.length} ${hits.length === 1 ? "chat" : "chats"}` : server?.q === dq ? "No chat has those words" : "Finding…"}
            </span>
            {showAi ? (
              <Button variant="ghost" size="sm" onClick={() => setAi(null)} data-testid="chat-search-back">{quickOn ? "Quick results" : "Word matches"}</Button>
            ) : (
              <Button variant="ghost" size="sm" onClick={askClaude} data-testid="chat-search-ai" title="A cheap Claude reads your chats and picks the ones you mean (takes a few seconds)">
                <Sparkles className="size-4 text-fg-3" />{quickOn ? "Look deeper" : "Ask Claude"}
              </Button>
            )}
          </div>
          {showAi ? (
            ai.error ? <p className="px-1 text-[13px] text-fg-2" data-testid="chat-search-error">{ai.error}</p>
              : ai.hits && <ChatRows hits={ai.hits} />
          ) : quickOn && quick?.error && !quick.busy ? (
            <p className="px-1 text-[13px] text-fg-2" data-testid="chat-search-error">{quick.error}</p>
          ) : (
            <ChatRows hits={shown} q={quickOn && quickHits ? undefined : dq} limit={50} />
          )}
        </>
      )}
    </section>
  );
}

const leave = () => (history.length > 1 ? history.back() : go("claude"));

function NewChat({ about, ticket, quote, list, text }: { about: string | null; ticket: string | null; quote: string | null; list: ChatView | null; text?: string }) {
  const { task, tasks, startChat, releaseChat, online, readOnly, version } = useStore();
  const { files, rec, over, drop } = useChatFiles();
  const made = useRef<string | null>(null); // the held chat a failed upload left, so Send again reuses it
  const ui = useUI();
  const phone = ui.layout === "phone";
  const { view } = usePebble();
  const [cwd, setCwd] = useState<string | null>(null);
  const [incognito, setIncognito] = useState(false);
  const [keep, setKeep] = useKeepPref();
  const t = about ? task(about) : undefined;
  // ?ticket=<project key>:<id>, from an Ask Alex's answer box (todo 8fgc): the chat runs in its project.
  const [tkey, tid] = ticket ? [ticket.slice(0, ticket.lastIndexOf(":")), ticket.slice(ticket.lastIndexOf(":") + 1)] : [null, null];
  const tproj = tkey ? view?.projects.find((p) => p.key === tkey) : undefined;
  const tk = tproj?.tickets.find((x) => x.id === tid);
  const project = cwd ? (view?.projects ?? []).find((p) => p.path === cwd) : undefined;
  const chats = openChats(tasks);
  const quoteBlock = quote && <blockquote className="mt-2 max-h-40 overflow-y-auto whitespace-pre-wrap border-l-[3px] border-line-strong pl-3 text-[13.5px] text-fg-2" data-testid="chat-about-quote">{quote}</blockquote>;
  const canAttach = !readOnly && online && !incognito;
  return (
    <div className={dropRing(over && canAttach)} data-testid="chat-new" {...(canAttach ? drop : {})}>
      {about || ticket || list ? <Header title="Chat with Claude" onBack={leave} />
        : <div className={cn("mx-auto w-full shrink-0", phone ? "px-(--pad-x)" : "max-w-(--content-max) px-(--pad-x)")}>
            <ScreenHeader oneLine sort={CHAT_SORT} title="Chats" sub={<span data-testid="count-line">{chats.length ? `${chats.length} open` : "none yet"}</span>} />
          </div>}
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className={cn("mx-auto grid w-full grid-cols-1 gap-4", about || ticket || list ? "max-w-(--page-max)" : "max-w-(--content-max)", "px-(--pad-x)", phone ? "py-3" : "py-4")}>
          {ticket ? (
            <div className="rounded-xl border border-line bg-raised px-4 py-3 text-[14px]" data-testid="chat-about-ticket">
              <div className="text-[12px] text-fg-3">About ticket {tid}{tproj ? ` in ${tproj.name}` : ""}</div>
              <div className="mt-0.5 text-fg">{tk ? tk.title : view ? "That ticket isn't open any more." : "Loading…"}</div>
              {quoteBlock}
            </div>
          ) : about ? (
            <div className="rounded-xl border border-line bg-raised px-4 py-3 text-[14px]" data-testid="chat-about-card">
              <div className="text-[12px] text-fg-3">About this task</div>
              <div className="mt-0.5 text-fg">{t ? t.title : version ? "That task isn't on this list." : about}</div>
              {quoteBlock}
            </div>
          ) : list ? (
            <div className="rounded-xl border border-line bg-raised px-4 py-3 text-[14px]" data-testid="chat-about-view">
              <div className="text-[12px] text-fg-3">About this list</div>
              <div className="mt-0.5 text-fg">{list.name}</div>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 text-[12.5px] text-fg-3">
                {list.query && <span className="font-mono text-[12px] text-fg-2" data-testid="chat-about-view-query">{list.query}</span>}
                <span className="tnum" data-testid="chat-about-view-count">{list.ids.length === 1 ? "1 item" : `${list.ids.length} items`} shown</span>
              </div>
              {quoteBlock}
            </div>
          ) : null}
          {/* Opened from a task, ticket or list it is that one new chat, not the Chats screen: no chat list
              (todo jes5, Alex: "it should not show list of chats we should be in the chat immediately"). */}
          {!(about || ticket || list) && <ChatSearch tasks={tasks} open={chats} showEmpty />}
        </div>
      </div>
      <Composer>
        <div className="mx-auto mb-2 flex w-full max-w-(--page-max) flex-wrap items-center gap-2" data-testid="chat-options">
          {!about && !ticket && !list && (
            <button type="button" data-testid="chat-project" data-value={cwd ?? ""} aria-label="Project"
              onClick={() => ui.setPick({ verb: "project", ids: [], project: { value: cwd, none: "Let Claude pick", onPick: setCwd } })}
              className={cn("flex h-8 max-w-full items-center gap-1.5 rounded-full border px-3 text-[13px] outline-none focus-visible:border-fg-4", cwd ? "border-fg-4 text-fg" : "border-line-strong text-fg-2")}>
              <span className="min-w-0 truncate">{cwd ? project?.name ?? shortPath(cwd) : "Let Claude pick"}</span>
              <ChevronDown className="size-3.5 shrink-0 text-fg-3" />
            </button>
          )}
          <span data-testid="chat-incognito-toggle">
            <button type="button" role="switch" aria-checked={incognito} aria-label="Incognito" disabled={!!made.current}
              onClick={() => { setIncognito(!incognito); if (!incognito) files.clear(); }}
              className={cn("flex h-8 items-center gap-1.5 rounded-full border px-3 text-[13px] outline-none focus-visible:border-fg-4 disabled:opacity-50", incognito ? "border-accent/50 bg-accent/10 text-fg" : "border-line-strong text-fg-2")}>
              <EyeOff className="size-3.5" />Incognito
            </button>
          </span>
          {incognito && <label className="flex items-center gap-1.5 text-[13px] text-fg-3" data-testid="chat-keep-new">
            Erase
            <select value={keep ?? ""} onChange={(e) => setKeep(parseKeep(e.target.value))} disabled={!!made.current} aria-label="When to erase"
              className="h-8 rounded-full border border-line-strong bg-raised px-2 text-[13px] text-fg outline-none">
              {KEEP_CHOICES.map((c) => <option key={c.label} value={c.value ?? ""}>{c.label}</option>)}
            </select>
          </label>}
        </div>
        {incognito && <p className="mx-auto mb-2 w-full max-w-(--page-max) text-[12.5px] text-fg-3" data-testid="chat-incognito-hint">Claude can read anything but only change files in its own throwaway folder. {keep === null ? "Leaving or closing the chat erases it (or 30 min with no activity)." : `The chat is erased after ${KEEP_CHOICES.find((c) => c.value === keep)?.label ?? keep + " min"} with no message; leaving does not erase it.`}</p>}
        <ReplyBox variant="pinned" autoFocus className="mx-auto w-full max-w-(--page-max)" label="Reply" placeholder="Message…" offlineOk={!incognito} initial={text}
          above={canAttach && <StagedFiles files={files} rec={rec} />} tools={canAttach && <AttachTools files={files} rec={rec} />}
          ready={files.staged.length > 0 && !files.uploading} onPasteFiles={canAttach ? files.addFiles : undefined}
          onSend={async (m) => {
            if (ticket && !(tk && tproj)) return false;   // its folder is not known yet
            const chosen = about || ticket || list ? null : cwd;
            const sending = !incognito && files.staged.length > 0;
            if (sending && files.uploading) return false;
            const text = m || (sending ? filesOnly(files.staged.length) : "");
            // With files the chat is made held, so its first turn waits until they are up (chat.release).
            const id = made.current ?? await startChat(text, { about, quote, view: list, cwd: chosen, ticket: tk && tproj ? { project: tproj.path, id: tk.id, title: tk.title } : undefined, incognito, keep_min: incognito ? keep : null, hold: sending });
            if (id) pickedProject(chosen);
            if (!id) return false;
            if (sending) {
              made.current = id;
              const ids = await files.sendAll(id);
              if (!ids || !await releaseChat(id, ids)) return false;
              files.clear();
            }
            go("claude", id);
            return true;
          }} />
      </Composer>
    </div>
  );
}

export function Chat() {
  const { route } = useUI();
  const c = route.params.get("c");
  // An old #/chat?c=<id> link is redirected to the chat's job page by useRoute (lib/router.ts).
  const about = route.params.get("about"), ticket = route.params.get("ticket"), quote = route.params.get("quote");
  const list = !about && !ticket ? viewParam(route.params) : null;   // Chat about this on a list (UI 15b)
  const text = route.params.get("text") ?? undefined;   // d/chat/<words> (todo hjee)
  return c ? null : <NewChat key={`${about ?? ""}|${ticket ?? ""}|${quote ?? ""}|${list ? route.params.get("vids") : ""}|${text ?? ""}`} about={about} ticket={ticket} quote={quote} list={list} text={text} />;
}
