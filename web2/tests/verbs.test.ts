// The verb table is the one place a verb is named (design-ground-up-ui.md 4.5, ticket UI 1).
// Run: node --experimental-strip-types --test web2/tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { KEYMAP, MOD as MOD_CAP } from "../src/keymap.ts";
import { PRIORITIES, REPEAT_LAST, SURFACES, VERBS, helpItems, keyCaps, paletteName, shortName, undoName, verb } from "../src/verbs.ts";

const src = (f: string) => readFileSync(new URL(`../src/${f}`, import.meta.url), "utf8");

test("every verb has a unique id and name, and the fields the table promises", () => {
  assert.equal(new Set(VERBS.map((v) => v.id)).size, VERBS.length);
  const names = VERBS.map((v) => v.name);
  // "Archive" is also the inverse of Add and Add a subtask; verbs themselves are unique.
  assert.equal(new Set(names).size, names.length);
  for (const v of VERBS) {
    assert.ok(v.name && typeof v.kinds === "string" && typeof v.value === "string" && Array.isArray(v.keys), v.id);
    assert.ok(v.cli === "" || v.cli.startsWith("todo "), `${v.id} cli`);
    assert.ok(v.inverse === null || v.inverse.name, `${v.id} inverse`);
  }
  // Reply and Chat about this cannot be unsent; Undo has no inverse.
  for (const id of ["reply", "chat", "undo"]) assert.equal(verb(id).inverse, null);
  assert.equal(verb("claude").inverse!.name, "Take back");
  assert.equal(verb("snooze").inverse!.cli, "todo unsnooze");
});

test("no two verbs share a key (4.10: R is Reply, Shift+R Repeat)", () => {
  const seen = new Map<string, string>();
  for (const v of VERBS) for (const k of v.keys) {
    const key = k.join("+");
    const other = seen.get(key);
    if (other) assert.fail(`${key}: ${other} and ${v.id}`);
    seen.set(key, v.id);
  }
});

test("the ? sheet reads the table", () => {
  for (const group of ["Act", "Edit the task"] as const) {
    const g = KEYMAP.find((x) => x.group === group)!;
    assert.deepEqual(g.items.slice(0, helpItems(group).length), helpItems(group));
  }
  assert.ok(KEYMAP.find((x) => x.group === "Act")!.items.includes(REPEAT_LAST), "`.` is in the sheet");
  const act = KEYMAP.find((x) => x.group === "Act")!.items;
  assert.deepEqual(act.find((i) => i.label === "Done")!.keys, [["X"]]);
  assert.deepEqual(keyCaps("archive"), ["Del"]);
  assert.equal(paletteName("done"), "Mark done");
  assert.deepEqual(PRIORITIES.map((p) => p.name), ["Important", "Normal", "Someday"]);
});

test("no surface spells a verb's name itself", () => {
  const words = new Set<string>();
  for (const v of VERBS) {
    words.add(v.name);
    if (v.palette) words.add(v.palette);
    if (v.inverse) words.add(v.inverse.name);
    if (v.help) words.add(v.help.label);
  }
  for (const p of PRIORITIES) words.add(p.name);
 
  for (const v of VERBS) if (v.short) words.add(v.short);
  const files = ["components/CommandPalette.tsx", "components/LinePicks.tsx", "components/RowSheet.tsx", "keyboard.ts", "keymap.ts",
    "App.tsx", "components/Row.tsx", "components/touch.tsx", "components/verbRun.ts", "screens/History.tsx"];
  const bad: string[] = [];
  for (const f of files) {
    const text = src(f);
    for (const w of words) {
      const esc = w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      // A string literal, or JSX text, that is exactly the word.
      if (new RegExp(`["'\`]${esc}["'\`]|>\\s*${esc}\\s*<`).test(text)) bad.push(`${f}: "${w}"`);
    }
  }
  assert.deepEqual(bad, [], "name these from src/verbs.ts");
});

// UI 15: the long-press sheet, the bulk bars, the hover buttons and the swipes draw the verbs SURFACES names.
test("every surface names verbs from the table", () => {
  const ids = new Set(VERBS.map((v) => v.id));
  const all = [...SURFACES.sheet, ...SURFACES.bar, ...SURFACES.phoneBar, ...SURFACES.hover,
    ...Object.values(SURFACES.swipe.open), ...Object.values(SURFACES.swipe.finished)];
  for (const spec of all) assert.ok(ids.has(spec.split(":")[0]), spec);
  // A value given in a surface is one the verb takes.
  for (const spec of SURFACES.sheet.filter((x) => x.includes(":"))) {
    const [id, value] = spec.split(":");
    assert.equal(id, "priority");
    assert.ok(PRIORITIES.some((p) => p.value === value), spec);
  }
  assert.equal(shortName("snooze"), "Snooze");
  assert.equal(shortName("archive"), "Archive");
});

test("the surfaces draw from SURFACES, not their own lists", () => {
  assert.match(src("components/RowSheet.tsx"), /SURFACES\.sheet\.map/);
  assert.match(src("App.tsx"), /SURFACES\.bar\.map/);
  assert.match(src("App.tsx"), /SURFACES\.phoneBar\.map/);
  assert.match(src("components/Row.tsx"), /SURFACES\.hover\.map/);
  assert.match(src("components/Row.tsx"), /SURFACES\.swipe\.open/);
});

test("every key in the table is one keyboard.ts handles", () => {
  const kb = src("keyboard.ts");
  for (const v of VERBS) for (const k of v.keys) {
    if (k[0] === MOD_CAP || k.length !== 1 && k[0] !== "⇧") continue;   // mod chords are matched by name below
    const key = k[k.length - 1];
    if (key === "↵" || key === "Del") continue;
    if (k[0] === "⇧") assert.match(kb, new RegExp(`${key.toLowerCase()}: "${v.id}"`), `${v.id}: shift+${key}`);
    else assert.match(kb, new RegExp(`case "${key === "F2" ? "F2" : key.toLowerCase()}":`), `${v.id}: ${key}`);
  }
  assert.match(kb, /case "\.":/);
});

// UI 17: History's button on a change is the inverse of the verb the change was (magictodo/history.py verb_of).
test("a change's button is named by its verb's inverse", () => {
  assert.equal(undoName("done"), verb("done").inverse!.name);
  assert.equal(undoName("snooze"), verb("snooze").inverse!.name);
  assert.equal(undoName("archive"), verb("archive").inverse!.name);
  assert.equal(undoName("unarchive"), verb("archive").name);
  assert.equal(undoName("add"), verb("add").inverse!.name);
  assert.equal(undoName("claude"), verb("claude").inverse!.name);
  assert.equal(undoName("takeback"), verb("claude").name);
  assert.equal(undoName("hide"), "Unhide");
  assert.equal(undoName("unhide"), verb("hide").name);
  assert.equal(undoName("priority"), verb("priority").inverse!.name);
  assert.equal(undoName("notes"), verb("undo").name);
  assert.equal(undoName(undefined, "done"), verb("done").inverse!.name);
});
