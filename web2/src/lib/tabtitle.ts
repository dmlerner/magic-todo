// The browser tab's title says what is on screen (todo pfhq: "title bars should show what we're talking about, ie
// chrome tabs"). Whatever is showing claims a name: a screen's header ("Today", "Tasks", a saved view) at SCREEN
// rank, an open item (a task, a chat, a ticket, a job, a doc) at ITEM rank. The highest rank wins, the newest claim
// breaking ties, and the tab reads "<name> – Magic to-do"; with no claim it is plain "Magic to-do". Most specific
// first, because a narrow tab shows only its first words. Under both, App names the route itself (FALLBACK).
/** Each screen's name as the sidebar says it, for the FALLBACK claim. */
export const SCREEN_NAMES: Record<string, string> = {
  today: "Today", all: "Tasks", claude: "Claude", settings: "Settings", history: "History", projects: "Projects", chat: "Chats",
  ready: "Ready", blocked: "Blocked", recent: "Recently added", cal: "Calendar", files: "Files", catchup: "Catch up", hidden: "Hidden",
};

export const APP_NAME = "Magic to-do";
/** The route's own name, for a screen whose header has no plain-text title (or none yet). */
export const FALLBACK = 0;
export const SCREEN = 1;
export const ITEM = 2;
/** A long task title would push everything else off the tab and out of the window list. */
const MAX = 80;

export type Claim = { name: string; rank: number; n: number };

/** The title for a set of claims: the highest rank, the newest of those; trimmed, one line, at most MAX chars. */
export function titleOf(cs: Iterable<Claim>): string {
  let best: Claim | null = null;
  for (const c of cs) if (c.name.trim() && (!best || c.rank > best.rank || (c.rank === best.rank && c.n > best.n))) best = c;
  if (!best) return APP_NAME;
  const one = best.name.replace(/\s+/g, " ").trim();
  const name = one.length > MAX ? `${one.slice(0, MAX - 1).trimEnd()}…` : one;
  return `${name} – ${APP_NAME}`;
}
