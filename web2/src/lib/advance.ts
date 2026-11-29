// Where an open item sits in the list it was opened from, and advance (docs/design-ground-up-ui.md 4.4,
// items 6 and 7). Pure, so web2/tests/advance.test.ts can read it.
//
// The list on screen states its sections as it renders (ui.listCtx: ViewScreen, Claude, Search). The detail
// bar reads it for "Claude, Needs you, 3 of 23" and previous / next. A verb that can take the item out of its
// section (Done, Snooze, Archive, Reply to a Needs you item, Mark read, Answer) arms advance with that
// section as it was; once the item has left it, the next item of the section opens (or the list, by the
// device preference). An item that stays where it was stays open.

/** `query`: the list's filter (the view's and what is typed), for Chat about this on the list (UI 15b). */
export type ListCtx = { screen: string; title: string; query?: string; sections: { name: string; ids: string[] }[] };

export type Position = {
  /** "Claude, Needs you" (the section's name left out when the list has one unnamed section). */
  label: string;
  section: string;
  index: number;
  count: number;
  prev: string | null;
  next: string | null;
};

export function positionIn(ctx: ListCtx, id: string): Position | null {
  const all = ctx.sections.flatMap((s) => s.ids);
  const at = all.indexOf(id);
  if (at < 0) return null;
  const sec = ctx.sections.find((s) => s.ids.includes(id))!;
  return {
    label: [...new Set([ctx.title, sec.name])].filter(Boolean).join(", "),
    section: sec.name,
    index: sec.ids.indexOf(id),
    count: sec.ids.length,
    prev: all[at - 1] ?? null,
    next: all[at + 1] ?? null,
  };
}

/** Armed by a verb: the item, and its section as it was when the verb was used. */
export type Armed = { id: string; screen: string; section: string; ids: string[]; at: number };

export function arm(ctx: ListCtx | null, id: string, now: number): Armed | null {
  const sec = ctx?.sections.find((s) => s.ids.includes(id));
  return ctx && sec ? { id, screen: ctx.screen, section: sec.name, ids: sec.ids, at: now } : null;
}

/** How long an armed verb waits for its item to leave the section (a reply leaves Needs you when the
 *  server has taken it). */
export const ARM_MS = 5000;

export type AdvancePref = "next" | "list";

/** What to do now: wait (the item is still in its section, and it is early), stay (the item stayed:
 *  advance is off), open the next item of the section, or close the detail (back to the list). */
export function decide(a: Armed, ctx: ListCtx | null, now: number, pref: AdvancePref):
  { do: "wait" } | { do: "stay" } | { do: "close" } | { do: "open"; id: string } {
  if (!ctx || ctx.screen !== a.screen) return { do: "stay" };
  const live = ctx.sections.find((s) => s.name === a.section)?.ids ?? [];
  if (live.includes(a.id)) return now - a.at > ARM_MS ? { do: "stay" } : { do: "wait" };
  if (pref === "list") return { do: "close" };
  // the one after it as the section was, still there; else the one before; else what the section starts with
  const i = a.ids.indexOf(a.id);
  const after = a.ids.slice(i + 1).find((x) => live.includes(x));
  const before = a.ids.slice(0, Math.max(0, i)).reverse().find((x) => live.includes(x));
  const to = after ?? before ?? live[0];
  return to ? { do: "open", id: to } : { do: "close" };
}
