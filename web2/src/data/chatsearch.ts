// The chat search box (todo 3g78, docs/chat.md "Search"). As Alex types, chats are matched here at
// once, over every chat the app holds (open and archived): the title fuzzily (lib/fuzzy.ts) and his
// first message as typed. Then the server's text search (GET /api/chats/search) adds what only the rest
// of the conversation holds, with a snippet. "Ask Claude" (?ai=1) has a cheap Claude pick the matches
// and say why. A query starting with "/" is one regex (lib/regex.ts, todo z83k), here and on the server.
// Pure functions, no React.
import { fuzzyScore, queryWords } from "../lib/fuzzy.ts";
import { queryRegex, regexSpans, regexTest } from "../lib/regex.ts";

type Chat = { id: string; title: string; notes: string; created: string; archived: string | null; order?: number; chat?: { said?: string } | null };

/** One result row: the chat, and the line shown under it (where the words were found, or Claude's why). */
export type ChatHit<T> = { task: T; line?: string; who?: "alex" | "claude" };
/** What the server answers (magictodo/chatsearch.py). */
export type ServerHit = { id: string; title: string; created: string; archived: string | null; snippet?: string; who?: "alex" | "claude"; why?: string };
export type ServerReply = { query: string; results: ServerHit[]; cost?: number | null };

/** Alex's first message: the notes without what routing appended (as chatItems in screens/Chat.tsx). */
export const firstMessage = (t: { title: string; notes: string }) => {
  const n = t.notes.split(/\n\n\[\d{4}-\d\d-\d\d Claude\]/)[0];
  return (n.trim() ? n : t.title).trim();
};

/** When Alex last spoke in the chat (ms): the server's `said` stamp, set on each message he sends, else
 *  when the chat was made (todo sb03). */
export const lastSaid = (t: Chat) => Date.parse(t.chat?.said || t.created) || 0;

/** The chat Alex spoke in last first; ties to the newer chat. */
export const bySaid = (a: Chat, b: Chat) => lastSaid(b) - lastSaid(a) || b.created.localeCompare(a.created) || (b.order ?? 0) - (a.order ?? 0);

/** Every chat, open first, each part by when Alex last spoke in it. */
export function allChats<T extends Chat>(tasks: readonly T[]): T[] {
  const cs = tasks.filter((t) => !!t.chat);
  return [...cs.filter((t) => !t.archived).sort(bySaid), ...cs.filter((t) => !!t.archived).sort(bySaid)];
}

/** The chats matching the query here: the title fuzzily, or every word in the title and first message as
 *  typed. Best first (title matches above message-only ones), ties to the newer chat; open before archived. */
export function localMatches<T extends Chat>(chats: readonly T[], q: string): ChatHit<T>[] {
  const rx = queryRegex(q);
  if (rx) {
    if (!rx.re) return rx.error ? [] : chats.map((task) => ({ task }));
    const re = rx.re;
    const inTitle = chats.filter((t) => re.test(t.title)).map((task) => ({ task }));
    const inMsg = chats.filter((t) => !re.test(t.title) && regexTest(rx, firstMessage(t)))
      .map((task) => ({ task, line: aroundAt(firstMessage(task), regexSpans(re, firstMessage(task).replace(/\s+/g, " ").trim(), 1)[0]?.[0] ?? 0), who: "alex" as const }));
    return [...inTitle.filter((h) => !h.task.archived), ...inTitle.filter((h) => !!h.task.archived), ...inMsg];
  }
  const ws = queryWords(q);
  if (!ws.length) return chats.map((task) => ({ task }));
  const out: { hit: ChatHit<T>; s: number; i: number }[] = [];
  chats.forEach((task, i) => {
    const title = fuzzyScore(ws, task.title);
    const msg = firstMessage(task);
    const low = (task.title + "\n" + msg).toLowerCase();
    const both = !title && ws.every((w) => low.includes(w)) ? 0.5 : 0;
    const s = Math.max(title, both);
    if (!s) return;
    const word = ws.find((w) => !task.title.toLowerCase().includes(w));
    out.push({ hit: both && word ? { task, line: around(msg, word), who: "alex" } : { task }, s: s - (task.archived ? 0.01 : 0), i });
  });
  out.sort((a, b) => b.s - a.s || a.i - b.i);
  return out.map((r) => r.hit);
}

/** The local hits, then the server's ones they lack (conversation-only matches), with their snippets. */
export function mergeServer<T extends Chat>(local: ChatHit<T>[], server: ServerHit[], task: (id: string) => T | undefined): ChatHit<T>[] {
  const have = new Set(local.map((h) => h.task.id));
  const more: ChatHit<T>[] = [];
  for (const s of server) {
    const t = task(s.id);
    if (!t || have.has(s.id)) continue;
    have.add(s.id);
    more.push({ task: t, line: s.snippet, who: s.who });
  }
  return [...local, ...more];
}

/** Claude's picks as rows, in its order, with its reason; ids the app doesn't hold are dropped. */
export function aiHits<T extends Chat>(server: ServerHit[], task: (id: string) => T | undefined): ChatHit<T>[] {
  return server.flatMap((s) => { const t = task(s.id); return t ? [{ task: t, line: s.why || undefined, who: "claude" as const }] : []; });
}

/** About 120 characters of `text` around the first `word`, on one line. */
export function around(text: string, word: string, size = 120): string {
  return aroundAt(text, text.replace(/\s+/g, " ").trim().toLowerCase().indexOf(word), size);
}

/** About `size` characters of `text` (spaces flattened) around position `i` of the flattened text. */
export function aroundAt(text: string, i: number, size = 120): string {
  const flat = text.replace(/\s+/g, " ").trim();
  if (i < 0) return flat.slice(0, size);
  const a = Math.max(0, i - Math.floor(size / 3)), b = Math.min(flat.length, a + size);
  return (a ? "…" : "") + flat.slice(a, b).trim() + (b < flat.length ? "…" : "");
}
