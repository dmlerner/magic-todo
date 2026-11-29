// Tiny hash router: #/today, #/all?q=list%3Ahouse (the filter, docs/design-calendar-filters.md 6.3; old ?list= and ?tag= links are rewritten to it), #/claude, #/settings, #/search (alias of #/all?in=all, the find widened), #/history, #/files, #/ready, #/blocked, #/recent (alias #/all?recent=1), #/catchup (the backlog by importance, docs/triage.md), #/cal?v=week&d=<day>&q=<filter>, #/chat?c=<id>, and /t/<id> on any of them.
import { useEffect, useState } from "react";
import { legacyQuery } from "./filter";
import { href, parseHash, PANE_PARAM, type Route, type Screen } from "./hash";

export { href, parseHash, PANE_PARAM };
export type { Route, Screen };

/** `replace`: no new history entry (previous / next and advance in the detail, so Back still leaves it). */
export function go(screen: Screen, task?: string | null, params?: Record<string, string>, replace = false) {
  const next = href(screen, task, params);
  if (location.hash === next) return;
  if (replace) location.replace(next); else location.hash = next;
}

/** Change one param of the current address (null removes it). `replace`: no new history entry (typing). */
export function setParam(key: string, value: string | null, replace = false) {
  const r = parseHash(location.hash);
  const params = Object.fromEntries(r.params);
  if (value) params[key] = value; else delete params[key];
  const next = href(r.screen, r.task, params);
  if (location.hash === next) return;
  if (replace) location.replace(next); else location.hash = next;
}

/** The filter of a route: `q`. Old ?list=x / ?tag=y links are rewritten to it (kept in the address, so Back works). */
function modern(r: Route): Route {
  const list = r.params.get("list"), tag = r.params.get("tag");
  if (r.screen !== "all" || (!list && !tag)) return r;
  const params = new URLSearchParams(r.params);
  params.delete("list"); params.delete("tag");
  params.set("q", legacyQuery(params.get("q"), list, tag));
  const next = href(r.screen, r.task, Object.fromEntries(params));
  history.replaceState(null, "", next);
  return parseHash(next);
}

/** #/search (the old Search screen) is the find line on Tasks, widened to everywhere: #/all?q=...&in=all. */
function searchAlias(r: Route): Route {
  if (r.screen !== ("search" as Screen)) return r;
  const params = new URLSearchParams(r.params);
  params.set("in", "all");
  const next = href("all", r.task, Object.fromEntries(params));
  history.replaceState(null, "", next);
  return parseHash(next);
}

/** The old Recent view of Tasks (#/all?recent=1) is the Recently added view, #/recent; its other params come along. */
function alias(r: Route): Route {
  if (r.screen !== "all" || r.params.get("recent") !== "1") return r;
  const params = new URLSearchParams(r.params);
  params.delete("recent");
  const next = href("recent", r.task, Object.fromEntries(params));
  history.replaceState(null, "", next);
  return parseHash(next);
}

/** An old #/chat?c=<id> link (a push notification, a bookmark) opens the chat as its job's page (MTD-5t9qlg). */
function current(): Route {
  const r = alias(modern(searchAlias(parseHash(location.hash))));
  const c = r.screen === "chat" && !r.task ? r.params.get("c") : null;
  if (!c) return r;
  const next = href("claude", c);
  history.replaceState(null, "", next);
  return parseHash(next);
}

export function useRoute(): Route {
  const [route, setRoute] = useState(current);
  useEffect(() => {
    const on = () => setRoute(current());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}
