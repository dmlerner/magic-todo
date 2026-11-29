// d/todo/<text> adds <text> as a task (todo ntes). The d/ short link passes the rest of the address
// through (d/todo/buy milk -> https://desktop...:8445/buy%20milk), the server answers any unknown page
// path with the app (server.py AppFiles) and the service worker already does, and launch.ts takes the
// path here, before React renders. Pure, so tests/pathadd.test.ts can run it under node.

/** Paths that are the app itself or the server's, never a task. */
const NOT_TEXT = /^(index\.html?|login|api|assets|icons|chat)(\/|$)|^(sw\.js|manifest\.json|build\.json|icon\.svg|favicon\.ico)$/i;

/** A query the app itself reads (launch.ts: the launcher shortcuts and the share target). */
export function isLaunchQuery(search: string): boolean {
  const q = new URLSearchParams(search);
  return ["capture", "share", "title", "text", "url"].some((k) => q.has(k));
}

function decode(s: string): string {
  try { return decodeURIComponent(s); } catch { return s; }
}

/** The text a page address means to add, or null for the app's own addresses. Arguments as in
 *  location.pathname (percent-encoded), location.search and location.hash. A "?" or "#" typed in the
 *  text starts the query or the hash, so both are put back: d/todo/call mom? #house -> "call mom? #house".
 *  Not a query the app reads (isLaunchQuery), nor a hash that is one of its routes ("#/..."). */
export function pathText(pathname: string, search = "", hash = ""): string | null {
  const raw = pathname.replace(/^\/+/, "").replace(/\/+$/, "");
  if (!raw) return null;
  let text = decode(raw);
  if (NOT_TEXT.test(text)) return null;
  if (search && !isLaunchQuery(search)) text += decode(search);
  if (hash && !hash.startsWith("#/")) text += decode(hash);
  text = text.trim();
  return text || null;
}

/** d/chat, d/todo/chat (todo hjee): /chat opens a new chat with Claude, /chat/<text> opens it with <text>
 *  in the box, not sent (Chrome's address bar re-offers old addresses, so a visit must not spend a turn).
 *  "" for a bare /chat, the text for /chat/<text>, null for any other address. Arguments as pathText's;
 *  a typed "?" or "#" comes back the same way. */
export function chatPath(pathname: string, search = "", hash = ""): string | null {
  const m = /^\/+chat(?:\/+(.*?))?\/*$/i.exec(pathname);
  if (!m) return null;
  let text = m[1] ? decode(m[1]) : "";
  if (text && search && !isLaunchQuery(search)) text += decode(search);
  if (text && hash && !hash.startsWith("#/")) text += decode(hash);
  return text.trim();
}

/** The app's address for a chat path: the new-chat screen, the text as its `text` parameter. */
export function chatHref(text: string): string {
  return "/#/chat" + (text ? "?" + new URLSearchParams({ text }).toString() : "");
}
