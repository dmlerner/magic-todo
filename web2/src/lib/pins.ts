// Navigation from pins (docs/design-ground-up-ui.md 4.2): the pinned views, in Alex's order, are the whole navigation.
// The phone's bar (the first four), the rail, the sidebar, the `g` chords and Browse all read this one list, so a drag in
// Browse (or `todo view pin NAME --position N`) changes all of them.
import { Bookmark, CalendarCheck2, CalendarDays, CircleCheck, Clock3, FileText, History, Inbox, ListChecks, Lock, MessageCircle, Sparkle, type LucideIcon } from "lucide-react";
import { viewHref, type SavedView } from "@/data/views";
export { BAR_PINS, PRIMARY_PINS, chordMap, pinsOf } from "./pinlist";
import { href, type Route } from "@/lib/router";

// A built-in's address is its screen's; Alex's own views open the Tasks screen (or the calendar) with their filter.
const BUILTIN_HREF: Record<string, string> = {
  today: href("today"), tasks: href("all"), claude: href("claude"), chats: href("chat"), calendar: href("cal"),
  ready: href("ready"), blocked: href("blocked"), recent: href("recent"), history: href("history"),
  files: href("files"), catchup: href("catchup"),
};
export const pinHref = (v: SavedView): string => (v.builtin && BUILTIN_HREF[v.slug]) || viewHref(v);

// The icon names of builtin_views.py; `hourglass` keeps Blocked's lock, which is how it looks today.
const ICONS: Record<string, LucideIcon> = {
  sun: CalendarCheck2, list: ListChecks, sparkles: Sparkle, "message-circle": MessageCircle, calendar: CalendarDays,
  "circle-check": CircleCheck, hourglass: Lock, clock: Clock3, history: History, "file-text": FileText, inbox: Inbox,
};
export const pinIcon = (v: SavedView): LucideIcon => ICONS[v.icon] ?? Bookmark;

/** Is the pin's view the open one? `loose`: the bar and rail light Tasks on any Tasks screen; the sidebar only on its own. */
export function pinOn(r: Route, v: SavedView, loose = false): boolean {
  const open = r.screen === "all" || r.screen === "cal" ? r.params.get("view") : null;
  if (!v.builtin) return !!open && (open === v.name || open === v.slug);
  switch (v.slug) {
    case "tasks": return r.screen === "all" && (loose || (!open && !(r.params.get("q") ?? "").trim()));
    case "calendar": return r.screen === "cal" && !open;
    case "chats": return r.screen === "chat";
    case "today": case "claude": case "ready": case "blocked": case "recent": case "history": case "files": return r.screen === v.slug;
    default: return pinHref(v) === location.hash;
  }
}

