// The built-in views as shipped (magictodo/builtin_views.py BUILTINS, the same JSON): what the engine draws before
// /api/views has answered once (a first visit, an older server). The server's records win as soon as they are here.
// tests/test_savedviews.py::test_web_builtins_match fails when the two differ.
import type { SavedView } from "./views";

type Shipped = Pick<SavedView, "slug" | "name" | "key" | "icon" | "query" | "group" | "layout" | "header" | "badge" | "pinned" | "sections">;

export const SHIPPED: Shipped[] = /*json*/[
 {
  "slug": "today",
  "name": "Today",
  "key": "t",
  "icon": "sun",
  "query": "",
  "group": "",
  "layout": "list",
  "header": "week",
  "badge": "Overdue",
  "pinned": true,
  "sections": [
   {
    "name": "Just added",
    "query": "who:me is:top is:active has:capture created:<1d",
    "cap": 5
   },
   {
    "name": "Important",
    "query": "who:me p:high is:active",
    "cap": 5
   },
   {
    "name": "Overdue",
    "query": "who:me due:overdue is:active -#upkeep",
    "cap": 0
   },
   {
    "name": "Due today",
    "query": "who:me due:today is:active -#upkeep",
    "cap": 0
   },
   {
    "name": "Upkeep",
    "query": "who:me #upkeep due:overdue,today is:active",
    "cap": 0
   },
   {
    "name": "Housekeeper",
    "query": "who:housekeeper due:overdue,today is:active",
    "cap": 0
   },
   {
    "name": "Next up",
    "query": "who:me due:+1d..+7d start:none,due -#upkeep",
    "cap": 0
   },
   {
    "name": "No date",
    "query": "who:me due:none is:top is:active -p:low -#upkeep",
    "cap": 5
   }
  ]
 },
 {
  "slug": "tasks",
  "name": "Tasks",
  "key": "e",
  "icon": "list",
  "query": "is:active",
  "group": "list",
  "layout": "list",
  "header": "",
  "badge": "",
  "pinned": true,
  "sections": []
 },
 {
  "slug": "claude",
  "name": "Claude",
  "key": "c",
  "icon": "sparkles",
  "query": "",
  "group": "",
  "layout": "list",
  "header": "usage",
  "badge": "Needs you",
  "pinned": true,
  "sections": [
   {
    "name": "Needs you",
    "query": "needs:me",
    "cap": 7
   },
   {
    "name": "Unread",
    "query": "is:unread -is:chat",
    "cap": 5
   },
   {
    "name": "Questions",
    "query": "kind:ticket is:question",
    "cap": 3
   },
   {
    "name": "Running",
    "query": "is:running",
    "cap": 0
   },
   {
    "name": "Queued",
    "query": "is:queued",
    "cap": 3
   },
   {
    "name": "Finished",
    "query": "is:finished is:top",
    "cap": 5
   }
  ]
 },
 {
  "slug": "chats",
  "name": "Chats",
  "key": "m",
  "icon": "message-circle",
  "query": "is:chat",
  "group": "",
  "layout": "list",
  "header": "",
  "badge": "",
  "pinned": true,
  "sections": []
 },
 {
  "slug": "calendar",
  "name": "Calendar",
  "key": "",
  "icon": "calendar",
  "query": "",
  "group": "day",
  "layout": "week",
  "header": "",
  "badge": "",
  "pinned": true,
  "sections": []
 },
 {
  "slug": "ready",
  "name": "Ready",
  "key": "r",
  "icon": "circle-check",
  "query": "is:ready",
  "group": "list",
  "layout": "list",
  "header": "",
  "badge": "",
  "pinned": true,
  "sections": []
 },
 {
  "slug": "blocked",
  "name": "Blocked",
  "key": "b",
  "icon": "hourglass",
  "query": "",
  "group": "",
  "layout": "list",
  "header": "",
  "badge": "",
  "pinned": true,
  "sections": [
   {
    "name": "Blocked",
    "query": "is:blocked",
    "cap": 0
   },
   {
    "name": "Snoozed",
    "query": "is:snoozed",
    "cap": 0
   }
  ]
 },
 {
  "slug": "recent",
  "name": "Recently added",
  "key": "",
  "icon": "clock",
  "query": "is:any is:top has:capture created:<14d",
  "group": "",
  "layout": "list",
  "header": "",
  "badge": "",
  "pinned": true,
  "sections": []
 },
 {
  "slug": "history",
  "name": "History",
  "key": "h",
  "icon": "history",
  "query": "kind:change by:me",
  "group": "day",
  "layout": "list",
  "header": "",
  "badge": "",
  "pinned": true,
  "sections": []
 },
 {
  "slug": "files",
  "name": "Files",
  "key": "f",
  "icon": "file-text",
  "query": "kind:file",
  "group": "",
  "layout": "list",
  "header": "",
  "badge": "",
  "pinned": true,
  "sections": []
 },
 {
  "slug": "catchup",
  "name": "Catch up",
  "key": "u",
  "icon": "inbox",
  "query": "",
  "group": "",
  "layout": "list",
  "header": "",
  "badge": "Important: to read",
  "pinned": true,
  "sections": [
   {
    "name": "Important: needs you",
    "query": "needs:me p:high",
    "cap": 0
   },
   {
    "name": "Important: to read",
    "query": "is:unread p:high",
    "cap": 0
   },
   {
    "name": "Needs you",
    "query": "needs:me p:none",
    "cap": 10
   },
   {
    "name": "To read",
    "query": "is:unread p:none",
    "cap": 10
   },
   {
    "name": "Someday: needs you",
    "query": "needs:me p:low",
    "cap": 5
   },
   {
    "name": "Someday: to read",
    "query": "is:unread p:low",
    "cap": 5
   }
  ]
 }
]/*end*/;

/** A shipped built-in as a record (sort '' = its own order). */
export function shipped(slug: string): SavedView | undefined {
  const i = SHIPPED.findIndex((b) => b.slug === slug);
  return i < 0 ? undefined : { ...SHIPPED[i], sort: "", position: i - 100, updated: "", builtin: true };
}
