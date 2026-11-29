// The pure half of the navigation pins (lib/pins.ts has the addresses and icons): no React, no icons, so node can test it.
import { SHIPPED } from "../data/builtins.ts";
import type { SavedView } from "../data/views.ts";

/** The pins: pinned views by position (the server's order), else the shipped built-ins before the first answer. */
export function pinsOf(all: SavedView[]): SavedView[] {
  const src = all.length ? all : SHIPPED.map((b, i) => ({ ...b, sort: "", position: i - 100, updated: "", builtin: true }));
  return src.filter((v) => v.pinned).sort((a, b) => a.position - b.position || a.name.localeCompare(b.name));
}

/** The phone's bar shows this many pins, then the add button. */
export const BAR_PINS = 4;

/** The desktop sidebar and the tablet rail show this many pins up front; the rest wait under "More"
 *  (docs/design-declutter.md: a few places at full weight, the others one tap away). */
export const PRIMARY_PINS = 5;

/** `g` then this opens the pin: its own letter, else its place (1 to 9). Letters the app uses for other jumps are never taken. */
const RESERVED = new Set(["p", "o", "s"]);
export function chordMap(pins: SavedView[]): Map<string, SavedView> {
  const m = new Map<string, SavedView>();
  pins.forEach((v, i) => { if (i < 9) m.set(String(i + 1), v); });
  for (const v of pins) if (v.key && !RESERVED.has(v.key) && !m.has(v.key)) m.set(v.key, v);
  return m;
}
