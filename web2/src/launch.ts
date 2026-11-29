// How the app was launched (MTD-hxxf9f). The manifest's launcher shortcuts open /?capture=me and
// /?capture=claude; its share target opens /?share=1&title=..&text=..&url=.. . Both mean "the capture
// box, ready": this runs once before React renders, puts a shared text into the box's draft (nothing is
// saved until he taps Add or Claude), remembers which send button the shortcut meant, drops the query
// from the address (a reload must not apply it twice) and says whether to open the box.
// An address with a path, /buy%20milk (d/todo/buy milk, todo ntes), means "add this task": the path is
// taken here (lib/pathadd.ts) and dropped from the address, and App's usePathAdd saves it.
// /chat and /chat/<text> (d/chat, todo hjee) become #/chat and #/chat?text=<text>: a new chat, nothing sent.
import { chatHref, chatPath, isLaunchQuery, pathText } from "@/lib/pathadd";
import { LAST_KEY } from "@/lib/sendkind";

const DRAFT_KEY = "magictodo.draft.main";   // the same key CaptureBar.tsx uses

export type Launch = { capture: boolean; add: string | null };

function sharedText(q: URLSearchParams): string {
  const parts: string[] = [];
  for (const p of [q.get("title"), q.get("text"), q.get("url")].map((s) => (s ?? "").trim())) {
    if (p && !parts.some((x) => x.includes(p))) parts.push(p);   // Chrome often repeats the link in text
  }
  return parts.join("\n");
}

function apply(): Launch {
  let add: string | null = null;
  try {
    const { pathname, search, hash } = location;
    const chat = chatPath(pathname, search, hash);   // d/chat (todo hjee): the new-chat screen, not a task
    if (chat !== null) { history.replaceState(null, "", chatHref(chat)); return { capture: false, add: null }; }
    add = pathText(pathname, search, hash);
    if (add) history.replaceState(null, "", "/" + (isLaunchQuery(search) ? search : "") + (hash.startsWith("#/") ? hash : ""));
  } catch { add = null; }
  return { ...launchQuery(), add };
}

function launchQuery(): { capture: boolean } {
  try {
    const q = new URLSearchParams(location.search);
    const mode = q.get("capture");
    // ?share=1 is the manifest's; a browser that rebuilds the query from the params alone sends only those
    const share = q.get("share") !== null || ["title", "text", "url"].some((k) => q.get(k) !== null);
    if (!share && mode !== "me" && mode !== "claude") return { capture: false };
    if (mode) localStorage.setItem(LAST_KEY, mode === "claude" ? "claude" : "add");
    if (share) {
      const text = sharedText(q);
      if (text) {
        const had = localStorage.getItem(DRAFT_KEY) ?? "";
        localStorage.setItem(DRAFT_KEY, had ? `${had}\n${text}` : text);
      }
    }
    history.replaceState(null, "", location.pathname + location.hash);
    return { capture: true };
  } catch {
    return { capture: false };
  }
}

export const LAUNCH: Launch = apply();
