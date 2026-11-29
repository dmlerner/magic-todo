// The pure half of the hash router (no React, so node's tests load it): the address grammar. `router.ts` adds the
// hooks and navigation. #/i/<kind>/<id> is the permalink of any item (docs/design-panes.md 5, lib/pane.ts).
import { parseRef, type PaneRef } from "./pane.ts";

export type Screen = "today" | "all" | "claude" | "settings" | "history" | "projects" | "chat" | "ready" | "blocked" | "recent" | "cal" | "files" | "catchup" | "hidden";
/** The Pebble ticket open in the detail frame: `?pt=<project key>:<id>` (components/Pebble re-exports it). */
export const PANE_PARAM = "pt";
/** `ref`: set for a permalink, `#/i/<kind>/<id>` (the app replaces it with the item's home, App's RefRoute). */
export type Route = { screen: Screen; task: string | null; params: URLSearchParams; ref: PaneRef | null };

export function parseHash(hash: string): Route {
  const [path, query = ""] = hash.replace(/^#/, "").split("?");
  const parts = path.split("/").filter(Boolean);
  if (parts[0] === "i") {   // a permalink: first, since a doc's path may hold a `t` segment
    let id = parts.slice(2).join("/");
    try { id = decodeURIComponent(id); } catch { /* keep it as written: parseRef rejects it if bad */ }
    return { screen: "today", task: null, params: new URLSearchParams(query), ref: parseRef(`${parts[1] ?? ""}:${id}`) };
  }
  if (parts[0] === "tasks") parts[0] = "all";            // the design's addresses: #/tasks is #/all, #/calendar is #/cal
  else if (parts[0] === "calendar") parts[0] = "cal";
  const screen = (["today", "all", "claude", "settings", "search", "history", "projects", "chat", "ready", "blocked", "recent", "cal", "files", "catchup", "hidden"].includes(parts[0]) ? parts[0] : "today") as Screen;
  const ti = parts.indexOf("t");
  return { screen, task: ti >= 0 ? parts[ti + 1] ?? null : null, params: new URLSearchParams(query), ref: null };
}

export function href(screen: Screen, task?: string | null, params?: Record<string, string>): string {
  const q = params && Object.keys(params).length ? "?" + new URLSearchParams(params).toString() : "";
  return `#/${screen}${task ? "/t/" + task : ""}${q}`;
}

