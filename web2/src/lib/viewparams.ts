// What is chosen on the spot is kept in the address, not on the device (docs/design-ground-up-ui.md 4.1
// rule 6): find text `q`, `sort`, `group`, `layout`, `section`. Pure: no React, so node tests run it.
// `layout` was `v` on the calendar; both are read, and `v` is still what the layout switch writes.
import { sortFromString, type Sort } from "./sort";
export { hashParams, writeParam } from "./address";

export const GROUPS = ["list", "status", "due", "who", "priority", "tag", "day"] as const;
export type Group = (typeof GROUPS)[number];
export const LAYOUTS = ["list", "week", "month"] as const;
export type Layout = (typeof LAYOUTS)[number];

export type ViewParams = {
  /** null: not in the address, so the view record's own sort applies; "default" in the address: the screen's own order on purpose. */
  sort: Sort | null;
  group: Group | null;
  layout: Layout | null;
  /** The section focused ("Show all 23": that section, uncapped), by its name's slug. */
  section: string | null;
};

const pick = <T extends string>(v: string | null, all: readonly T[]): T | null => (v && (all as readonly string[]).includes(v) ? (v as T) : null);

export function viewParams(params: URLSearchParams): ViewParams {
  const sort = params.get("sort");
  return {
    sort: sort === null ? null : sortFromString(sort),
    group: pick(params.get("group"), GROUPS),
    layout: pick(params.get("layout") ?? params.get("v"), LAYOUTS),
    section: params.get("section") || null,
  };
}

/** A section's name as it is written in the address: "Needs you" is `needs-you`. */
export const sectionSlug = (name: string) => name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
