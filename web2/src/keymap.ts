// The keyboard map, in one place: keyboard.ts implements it, the "?" sheet (HelpSheet), the
// empty detail pane and Settings show it. docs/design-v2.md lists the same keys.

import { helpItems, MOD as mod, REPEAT_LAST, shortName, SURFACES, verb } from "./verbs.ts";

/** keys: alternatives; each is a sequence of key caps ("G", "T" = g then t). */
export type KeyDef = { keys: string[][]; label: string };

export const KEYMAP: { group: string; items: KeyDef[] }[] = [
  {
    group: "Move around",
    items: [
      { keys: [["J"], ["↓"]], label: "Next task" },
      { keys: [["K"], ["↑"]], label: "Previous task" },
      { keys: [["E"], ["↵"]], label: "Open it" },
      { keys: [["Esc"]], label: "Clear the selection, then close the task" },
      { keys: [["/"]], label: "Find (done and archived too, Pebble tickets)" },
      { keys: [[mod, "K"]], label: "Command palette" },
      { keys: [["?"]], label: "These shortcuts" },
      { keys: [["["]], label: "Hide or show the sidebar (desktop) or the rail (tablet)" },
      { keys: [["]"]], label: "Hide or show the open item's pane (desktop)" },
      { keys: [["\\"]], label: "Hide or show the list beside the open item, so the item takes the whole width (desktop)" },
      { keys: [["I"]], label: "Hide or show the open task's time and files (the side panel, or its fold)" },
      { keys: verb("full").keys, label: `${verb("full").name} (${verb("full").inverse!.name}: F or Esc)` },
      { keys: verb("popout").keys, label: `${verb("popout").name}: the open item or screen in its own window (desktop, tablet)` },
      { keys: verb("link").keys, label: `${verb("link").name}: to the open item, the cursor's task or the screen` },
      { keys: [["!"]], label: "Report a bug or an idea (from any screen)" },
    ],
  },
  {
    group: "Go to",   // the pins' own letters are added by goToItems (the sheet reads the pinned views)
    items: [
      { keys: [["G", "S"]], label: "Settings" },
      { keys: [["G", "P"]], label: "Up to the parent task" },
      { keys: [["G", "O"]], label: "Out to the top-level (root) task" },
    ],
  },
  {
    group: "Act",
    items: [...helpItems("Act"), REPEAT_LAST],
  },
  {
    group: "Edit the task",
    items: helpItems("Edit the task"),
  },
  {
    group: "Select",
    items: [
      { keys: [["Space"]], label: "Select / unselect" },
      { keys: [["⇧", "J"], ["⇧", "↓"]], label: "Extend down" },
      { keys: [["⇧", "K"], ["⇧", "↑"]], label: "Extend up" },
      { keys: [[mod, "A"]], label: "Select every task shown" },
      { keys: [[mod, "Click"], ["⇧", "Click"]], label: "Add one / a range with the mouse" },
    ],
  },
  {
    group: "Reorder (Tasks)",
    items: [
      { keys: [[mod, "↑"], [mod, "↓"]], label: "Reorder (your order)" },
      { keys: [[mod, "→"]], label: "Make it a subtask of the one above" },
      { keys: [[mod, "←"]], label: "Out one level" },
      { keys: [["Drag"]], label: "Reorder; drop on the middle of a task to nest; on a list to move" },
    ],
  },
];

/** The pinned views' chords for the sheet: `g` then a view's letter, or its place 1 to 9 (lib/pins.ts chordMap). */
export function goToItems(pins: { name: string; key: string }[], chords: Map<string, unknown>): KeyDef[] {
  return pins.map((v, i) => {
    const letter = v.key && [...chords].some(([k, x]) => k === v.key && (x as { name: string }).name === v.name) ? v.key.toUpperCase() : "";
    return { keys: letter && i < 9 ? [["G", letter], ["G", String(i + 1)]] : [["G", i < 9 ? String(i + 1) : "?"]], label: v.name };
  });
}

/** Touch: what the fingers do (shown in the sheet on touch screens). */
export const GESTURES: { gesture: string; label: string }[] = [
  { gesture: "Tap the circle", label: verb("done").name },
  { gesture: "Swipe right", label: verb(SURFACES.swipe.open.right).name },
  { gesture: "Swipe left", label: `${shortName(SURFACES.swipe.open.left)}: back tomorrow (Undo and Pick a day are in History)` },
  { gesture: "Swipe a done one left", label: `${verb(SURFACES.swipe.finished.left).name}: out of every list, and out of Claude's Finished (Undo is in History)` },
  { gesture: "Swipe an unread one right", label: verb(SURFACES.swipe.finished.right).name },
  { gesture: "Long-press a row", label: "Every verb for it, or Select to pick several" },
  { gesture: "Tap the row", label: "Open the task" },
];

/** The short list for the empty detail pane. */
export const KEY_SUMMARY: [string, string][] = [
  ["J K", "move"], ["X", verb("done").name.toLowerCase()], ["S", shortName("snooze").toLowerCase()], ["↵", "open"], ["M", verb("move").name.toLowerCase()], ["Space", "select"], [".", "again"],
  ["N", "add"], ["/", "filter, or find"], [`${mod} K`, "commands"], ["?", "all shortcuts"],
];

export const MOD = mod;
