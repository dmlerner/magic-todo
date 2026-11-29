// The verb table (design-ground-up-ui.md 4.5), the one place a verb is named. Every surface that
// shows a verb reads its name and key from here: the key map and "?" sheet (keymap.ts), the command
// palette, the long-press sheet. tests/verbs.test.ts fails when one of those files spells a verb's
// name itself, and tests/test_verbs.py checks the CLI words against `todo`. Plain data, no imports, so
// node can load it in tests.

export const MOD = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl";

export type Inverse = {
  /** The inverse's own name ("Unsnooze"); the button in History and the Undo pill read it. */
  name: string;
  keys?: string[][];
  cli?: string;
  /** How Alex says it; todo-nl's prompt is built from these (magictodo/nl.py verb_words). */
  said?: string[];
};

export type Verb = {
  id: string;
  /** Today's word for it, on every surface. */
  name: string;
  /** What it works on. */
  kinds: string;
  /** What value it takes; "" when none. */
  value: string;
  /** Key alternatives; each is a sequence of key caps ("G", "T" = g then t). */
  keys: string[][];
  /** The CLI command today; "" when the app only has it. */
  cli: string;
  /** What takes it back; null when it cannot be unsent. */
  inverse: Inverse | null;
  /** The line in the "?" sheet, and its group; omitted when the sheet lists it under "Move around"/"Select". */
  help?: { group: "Act" | "Edit the task"; label: string };
  /** The palette's phrase when it is longer than the name ("Mark done"). */
  palette?: string;
  /** The word on a button, a swipe or the bulk bar when the name is too long for it ("Move"). */
  short?: string;
  /** How Alex says it, retired words included ("not today X"); todo-nl's prompt is built from the table
   *  (magictodo/nl.py verb_words), so a new verb or word here reaches the voice path too. */
  said?: string[];
};

export const VERBS: Verb[] = [
  { id: "open", name: "Open", kinds: "any item", value: "", keys: [["E"], ["↵"]], cli: "todo show", inverse: { name: "Close", keys: [["Esc"]] } },
  { id: "done", name: "Done", palette: "Mark done", kinds: "a task", value: "", keys: [["X"]], cli: "todo done", inverse: { name: "Not done", cli: "todo undo", said: ["I didn't do X after all"] },
    said: ["I did X", "X is done", "I cleaned X"],
    help: { group: "Act", label: "Done" } },
  { id: "snooze", name: "Snooze…", kinds: "a task", value: "a day; tomorrow when none is given", keys: [["S"]], short: "Snooze", cli: "todo snooze", inverse: { name: "Unsnooze", cli: "todo unsnooze", said: ["actually do X today", "unsnooze X"] },
    said: ["snooze X", "not today X", "skip X today", "X can wait until Saturday"],
    help: { group: "Act", label: "Snooze…" } },
  { id: "move", name: "Move…", kinds: "a task", value: "a list, or a task to go under", keys: [["M"]], short: "Move", cli: "todo move", inverse: { name: "Move back" },
    help: { group: "Act", label: "Move…: to a list, or under a task" } },
  { id: "claude", name: "Give to Claude", kinds: "a task", value: "a folder, optional", keys: [["C"]], short: "Claude", cli: "todo edit --assign claude", inverse: { name: "Take back", keys: [["C"]], cli: "todo edit --assign none", said: ["take X back from Claude"] },
    said: ["give X to Claude", "have Claude do X (a task already on the list)"],
    help: { group: "Act", label: "Give to Claude / Take back" } },
  { id: "priority", name: "Priority…", kinds: "a task", value: "Important, Normal or Someday", keys: [["P"]], cli: "todo edit --priority", inverse: { name: "Priority back" },
    said: ["X is important", "X can be someday", "make X normal"],
    short: "Priority",
    help: { group: "Act", label: "Priority: 1 Important, 2 Normal, 3 Someday" } },
  { id: "archive", name: "Archive", kinds: "a task, a chat", value: "", keys: [["Del"]], cli: "todo archive", inverse: { name: "Unarchive", cli: "todo unarchive" },
    said: ["archive X", "get rid of X", "I'm not doing X"],
    help: { group: "Act", label: "Archive (nothing is deleted)" } },
  { id: "undo", name: "Undo", kinds: "the newest change", value: "", keys: [["U"], [MOD, "Z"]], cli: "todo undo", inverse: null,
    help: { group: "Act", label: "Undo this device's newest change" } },
  { id: "add", name: "Add", kinds: "", value: "text", keys: [["N"]], cli: "todo capture", inverse: { name: "Archive" },
    help: { group: "Act", label: "Add" } },
  { id: "due", name: "Due date…", kinds: "a task", value: "a day, and the repeat", keys: [["D"]], short: "Due", cli: "todo edit --due", inverse: { name: "Due date back" },
    said: ["X is due Friday", "move X to tomorrow"],
    help: { group: "Edit the task", label: "Due date" } },
  { id: "repeat", name: "Repeat…", kinds: "a task", value: "an interval", keys: [["⇧", "R"]], cli: "todo edit --every", inverse: { name: "Repeat back" },
    said: ["X every 3 weeks"],
    help: { group: "Edit the task", label: "Repeat" } },
  { id: "list", name: "List…", kinds: "a task", value: "a list", keys: [["L"]], cli: "todo edit --list", inverse: { name: "Move back" },
    said: ["put X on the house list"],
    help: { group: "Edit the task", label: "List" } },
  { id: "tags", name: "Tags…", kinds: "a task", value: "tags", keys: [["T"]], short: "Tags", cli: "todo edit --tag", inverse: { name: "Tags back" },
    said: ["tag X as errands"],
    help: { group: "Edit the task", label: "Tags" } },
  { id: "subtask", name: "Add a subtask", kinds: "a task", value: "text", keys: [["A"]], cli: "todo add --parent", inverse: { name: "Archive" },
    said: ["add subtask X to Y", "under Y, X"],
    help: { group: "Edit the task", label: "Add a subtask" } },
  { id: "rename", name: "Rename", kinds: "a task", value: "text", keys: [["F2"]], cli: "todo edit", inverse: { name: "Name back" },
    help: { group: "Edit the task", label: "Rename" } },
  { id: "block", name: "Blocked by…", kinds: "a task", value: "a task", keys: [["B"]], short: "Blocked by", cli: "todo block", inverse: { name: "Unblock", cli: "todo unblock", said: ["X isn't blocked any more"] },
    said: ["X after Y", "X is blocked on Y", "X waits for Y"],
    help: { group: "Edit the task", label: "Blocked by another task" } },
  { id: "seen", name: "Mark read", kinds: "a finished Claude task", value: "", keys: [["⇧", "I"]], short: "Read", cli: "todo read", inverse: { name: "Mark unread", keys: [["⇧", "U"]], cli: "todo read --unread" },
    said: ["I read what Claude did on X", "mark X read"],
    help: { group: "Act", label: "Mark read (⇧U: unread)" } },
  { id: "reply", name: "Reply", kinds: "a Claude task, a question, a chat", value: "text", keys: [["R"]], cli: "todo reply", inverse: null,
    said: ["reply to X: ...", "tell Claude on X ...", "answer X ..."],
    help: { group: "Act", label: "Reply to Claude" } },
  { id: "chat", name: "Chat", palette: "Chat with Claude", kinds: "any item", value: "text", keys: [["⇧", "C"]], cli: "todo chat --about", inverse: null,
    help: { group: "Act", label: "Chat with Claude about it" } },
  // Panes (docs/design-panes.md 6.6): Hide, Full screen, Pop out, Copy link, on any item and (but Hide) any screen.
  { id: "hide", name: "Hide", kinds: "a task, a chat, a ticket, a job", value: "", keys: [["H"]], cli: "todo hide", inverse: { name: "Unhide", cli: "todo unhide" },
    help: { group: "Act", label: "Hide (out of sight until you unhide it; nothing about it changes)" } },
  { id: "full", name: "Full screen", kinds: "any item, any screen", value: "", keys: [["F"]], cli: "", inverse: { name: "Exit full screen", keys: [["F"], ["Esc"]] } },
  // In the full-screen layout only: open this item or screen full screen every time, on this layout class (F11).
  { id: "fullalways", name: "Always open full screen", kinds: "any item, any screen", value: "", keys: [], cli: "", inverse: { name: "Stop opening full screen" } },
  { id: "popout", name: "Pop out", kinds: "any item, any screen", value: "", keys: [["O"]], cli: "", inverse: null },
  // The Android app's Pop out (one window there): a launcher shortcut to the permalink (design-panes F7). No key.
  { id: "pin", name: "Pin to home screen", kinds: "any item, any screen", value: "", keys: [], cli: "", inverse: null },
  { id: "link", name: "Copy link", kinds: "any item, any screen", value: "", keys: [["Y"]], cli: "todo link", inverse: null },
  { id: "stop", name: "Stop", kinds: "a running task", value: "", keys: [], cli: "todo stop", inverse: { name: "Run again", cli: "todo again" } },
  { id: "again", name: "Run again", kinds: "a finished task", value: "", keys: [], cli: "todo again", inverse: { name: "Stop", cli: "todo stop" } },
  { id: "reorder", name: "Reorder", kinds: "a task", value: "up, down, in, out", keys: [[MOD, "↑"], [MOD, "↓"]], cli: "todo move", inverse: { name: "Move back" } },
];

/** A verb's row, by id. Throws on a typo, so a wrong id fails the build's tests, not silently. */
export function verb(id: string): Verb {
  const v = VERBS.find((x) => x.id === id);
  if (!v) throw new Error(`no verb "${id}"`);
  return v;
}

/** What the palette calls a verb. */
export const paletteName = (id: string): string => { const v = verb(id); return v.palette ?? v.name; };
/** The key caps for the palette's badge: the first alternative, undefined when the verb has no key. */
export const keyCaps = (id: string): string[] | undefined => verb(id).keys[0];

/** The three priorities (value of the Priority verb); "Normal" is the stored `null`. */
export const PRIORITIES = [
  { value: "high" as const, name: "Important" },
  { value: null, name: "Normal" },
  { value: "low" as const, name: "Someday" },
];
export const priorityName = (p: "high" | "low" | null): string => PRIORITIES.find((x) => x.value === p)!.name;

/** The "?" sheet's lines for one group, read from the table. */
export function helpItems(group: "Act" | "Edit the task"): { keys: string[][]; label: string }[] {
  return VERBS.filter((v) => v.help?.group === group).map((v) => ({ keys: v.keys, label: v.help!.label }));
}

/** The word for a button, a swipe or the bulk bar. */
export const shortName = (id: string): string => { const v = verb(id); return v.short ?? v.name; };

/** `.` (4.5, item 4): not a verb itself, but the "?" sheet lists it with the verbs. */
export const REPEAT_LAST = { keys: [["."]], label: "Do the last verb again, on what is selected now" };

/** Which verbs each touch and mouse surface shows, in order (UI 15). The surfaces draw these ids, with the
 *  names above and the icons in components/verbIcons.tsx; tests/verbs.test.ts checks every id is a verb.
 *  `sheet`: the long-press sheet ("priority:high" is the Priority verb with its value, one tap).
 *  `bar`: the bulk bar for a selection (tablet and desktop float it; the phone's replaces the tabs).
 *  `hover`: the button that shows on a row under the mouse (desktop).
 *  `swipe`: what each direction does, for an open task and a finished one. */
export const SURFACES = {
  sheet: ["done", "snooze", "due", "priority:high", "priority:low", "claude", "seen", "chat", "move", "tags", "block", "archive"],
  bar: ["done", "snooze", "due", "move", "priority", "tags", "claude", "archive"],
  phoneBar: ["done", "snooze", "move", "claude", "archive"],
  hover: ["snooze"],
  swipe: { open: { right: "done", left: "snooze" }, finished: { right: "seen", left: "archive" } },
} as const;

/** The button on a change in History (4.5 rule 3): named by the inverse of the verb the change was (the server's
 *  `verb`, magictodo/history.py verb_of). A change that was itself an inverse (`unarchive`, `takeback`) is undone by
 *  its verb, so the button is the verb's name. A change with no verb of its own (notes, a mixed edit) says Undo. */
export function undoName(verbId: string | undefined, op?: string): string {
  const id = verbId ?? (op === "add" || op === "done" || op === "snooze" || op === "archive" || op === "unarchive" ? op : "edit");
  if (id === "unarchive") return verb("archive").name;
  if (id === "takeback") return verb("claude").name;
  if (id === "unhide") return verb("hide").name;
  return VERBS.find((v) => v.id === id)?.inverse?.name ?? verb("undo").name;
}
