// A task's chats, inside the task (docs/design-panes.md 7, docs/chat.md "From a reply box"). A chat is still a
// top-level task with `chat.about` = this task; this part finds them on the client, draws the newest one in
// place (its transcript, and a pane menu so it can be popped out, filled, linked or hidden like any item) and the
// older ones as one line each. `useTaskChat` is what the composer's chat mode sends through; it never navigates.
// A ticket's pane has the same part for chats with `chat.ticket` (`useItemChat`, docs/design-panes.md F10).
import { MessageCircle, Plus, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useStore } from "@/data/store";
import type { ChatTicket, Task } from "@/data/types";
import { bySaid } from "@/data/chatsearch";
import { isIncognito } from "@/data/incognito";
import { isUnread, runFor } from "@/data/selectors";
import { Button } from "@/components/ui/button";
import { PaneMenu } from "@/components/PaneMenu";
import { afterPaint } from "@/components/Frame";
import { ago } from "@/lib/dates";
import { cn } from "@/lib/utils";
import { ChatThread } from "@/screens/TaskPage";

/** The chats about `taskId` that show on its page: not archived, hidden or incognito; the one Alex last spoke in first. */
export const chatsAbout = (tasks: readonly Task[], taskId: string): Task[] => shownChats(tasks, (t) => t.chat?.about === taskId);

/** The chats about a Pebble ticket (`chat.ticket`: its project's folder and id) that show in its pane (F10). */
export const chatsAboutTicket = (tasks: readonly Task[], tk: ChatTicket): Task[] =>
  shownChats(tasks, (t) => !t.chat?.about && t.chat?.ticket?.id === tk.id && folder(t.chat.ticket.project) === folder(tk.project));

const folder = (p: string) => p.replace(/\/+$/, "");

const shownChats = (tasks: readonly Task[], about: (t: Task) => boolean): Task[] =>
  tasks.filter((t) => about(t) && !t.archived && !t.hidden && !isIncognito(t)).sort(bySaid);

/** What a chat in place is about: a task, or a ticket. */
export type ChatSubject = { about: string } | { ticket: ChatTicket };

export type TaskChat = {
  chats: Task[];
  /** The chat shown in place and continued by `send`; undefined: none yet, or "New chat" was pressed. */
  active: Task | undefined;
  setActive: (id: string) => void;
  /** Make the next message start a fresh chat ("New chat"). */
  startNew: () => void;
  /** Continue the active chat, or start one about the subject. False: nothing was sent (the words go back to the box).
   *  The quote set by `setQuote` goes with it and is then cleared. */
  send: (text: string, files?: number[]) => Promise<boolean>;
  /** The passage the next message is about (selected text, F10), drawn above the box; null: none. */
  quote: string | null;
  setQuote: (q: string | null) => void;
  /** Counts up whenever the Chats part should scroll into view. */
  revealed: number;
};

export function useTaskChat(taskId: string): TaskChat {
  return useItemChat(taskId, { about: taskId });
}

/** The in-place chat of the item keyed `key` (a task's id, a ticket's `<project key>:<id>`). */
export function useItemChat(key: string, subject: ChatSubject): TaskChat {
  const { tasks, startChat, reply } = useStore();
  const fresh = { id: key, pick: null as string | null, revealed: 0, quote: null as string | null };
  const [st, setSt] = useState(fresh);
  const cur = st.id === key ? st : fresh;   // another item's page starts clean
  const tk = "ticket" in subject ? subject.ticket : null;
  const chats = useMemo(() => (tk ? chatsAboutTicket(tasks, tk) : chatsAbout(tasks, key)), [tasks, key, tk?.project, tk?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const active = cur.pick === "new" ? undefined : chats.find((c) => c.id === cur.pick) ?? chats[0];
  const upd = useCallback((f: (s: typeof fresh) => Partial<typeof fresh>) => setSt((s) => { const c = s.id === key ? s : { id: key, pick: null, revealed: 0, quote: null }; return { ...c, ...f(c) }; }), [key]);
  const setActive = useCallback((id: string) => upd(() => ({ pick: id })), [upd]);
  const startNew = useCallback(() => upd(() => ({ pick: "new" })), [upd]);
  const setQuote = useCallback((q: string | null) => upd(() => ({ quote: q?.trim() || null })), [upd]);
  const send = useCallback(async (text: string, files?: number[]) => {
    const quote = cur.quote;
    if (active) {
      if (!await reply(active.id, text, files, quote)) return false;
    } else {
      const id = await startChat(text, tk ? { ticket: tk, quote } : { about: key, quote });
      if (!id) return false;
      upd(() => ({ pick: id }));
    }
    upd((s) => ({ revealed: s.revealed + 1, quote: null }));
    return true;
  }, [active, reply, startChat, key, tk?.project, tk?.id, tk?.title, upd, cur.quote]); // eslint-disable-line react-hooks/exhaustive-deps
  return { chats, active, setActive, startNew, send, quote: cur.quote, setQuote, revealed: cur.revealed };
}

/** The passage the next message is about, above the composer's box, with a "×" to drop it (F10). */
export function QuoteChip({ quote, onClear }: { quote: string; onClear: () => void }) {
  return (
    <div className="mx-auto mb-1.5 flex w-full max-w-(--page-max) items-start gap-1" data-testid="chat-quote">
      <blockquote className="max-h-24 min-w-0 flex-1 overflow-y-auto whitespace-pre-wrap border-l-[3px] border-line-strong pl-3 text-[13.5px] leading-[19px] text-fg-2">{quote}</blockquote>
      <button type="button" aria-label="Drop the quote" data-testid="chat-quote-off" onClick={onClear}
        className="grid size-6 shrink-0 place-items-center rounded-full text-fg-3 hover:bg-white/[0.08] hover:text-fg"><X className="size-3.5" /></button>
    </div>
  );
}

/** The Chats part: drawn only when the task has a chat. Quiet: a heading, the newest chat open, the rest as lines. */
export function TaskChats({ about, tc, onNew }: { about: string; tc: TaskChat; onNew: () => void }) {
  const { now, runs, loadDetail, watchActivity, markSeen, readOnly } = useStore();
  const root = useRef<HTMLElement>(null);
  const { chats, active } = tc;
  const run = active ? runFor(runs, active.id) : undefined;
  const id = active?.id;
  // the open chat is loaded and watched, and read once it is on screen, as the page does for itself
  useEffect(() => (id ? afterPaint(() => { loadDetail(id); }) : undefined), [id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => (id ? afterPaint(() => watchActivity(id)) : undefined), [id, watchActivity]);
  useEffect(() => afterPaint(() => { if (id && run && isUnread(run)) markSeen(id, true); }), [id, run?.run?.seen, run?.status]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (tc.revealed) root.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [tc.revealed]);
  if (!chats.length) return null;
  const others = chats.filter((c) => c.id !== id);
  return (
    <section ref={root} aria-label="Chats" data-testid="task-chats" data-about={about} className="grid grid-cols-1 gap-3">
      <div className="flex items-center gap-1">
        <h3 className="text-[13px] font-semibold text-fg-2">Chats <span className="font-normal text-fg-3 tnum" data-testid="task-chats-count">{chats.length}</span></h3>
        {run?.status === "running" && <span className="ml-1 size-2 shrink-0 rounded-full bg-claude animate-pulse-dot" aria-label="Running" data-testid="task-chat-running" />}
        <span className="ml-auto flex items-center">
          {!readOnly && <Button variant="ghost" size="sm" className="text-fg-3" data-write data-testid="chat-new-here" onClick={onNew}><Plus />New chat</Button>}
          {active && <PaneMenu refv={{ kind: "task", id: active.id }} />}
        </span>
      </div>
      {active && (
        <div data-testid="task-chat" data-chat-id={active.id} title={active.title}><ChatThread task={active} inline /></div>
      )}
      {others.length > 0 && (
        <div className="grid grid-cols-1 border-t border-line pt-1" data-testid="task-chat-others">
          {others.map((c) => (
            <button key={c.id} type="button" onClick={() => tc.setActive(c.id)} data-testid="task-chat-row" data-chat-id={c.id}
              className={cn("flex min-h-10 w-full min-w-0 items-center gap-2 rounded-lg px-1 text-left text-[13.5px] text-fg-2 hover:text-fg")}>
              <MessageCircle className="size-3.5 shrink-0 text-fg-4" />
              <span className="min-w-0 flex-1 truncate">{c.title}</span>
              <span className="shrink-0 text-[12px] text-fg-3">{ago(c.chat?.said ?? c.created, now)}</span>
            </button>
          ))}
        </div>
      )}
    </section>
  );
}

/** Chat mode as Alex last left it on an item's page, for this app session (todo jxsx: it must outlive the page
 *  being left or re-drawn). undefined: he hasn't chosen on this page yet. */
const CHAT_MODE_KEY = "mtd.chatMode.";
export function storedChatMode(key: string): boolean | undefined {
  try {
    const v = sessionStorage.getItem(CHAT_MODE_KEY + key);
    return v === null ? undefined : v === "1";
  } catch { return undefined; }
}
export function rememberChatMode(key: string, on: boolean) {
  try { sessionStorage.setItem(CHAT_MODE_KEY + key, on ? "1" : "0"); } catch { /* private mode: this page only */ }
}
