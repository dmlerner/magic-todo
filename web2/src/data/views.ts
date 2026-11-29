// Saved views (docs/design-calendar-filters.md 6.5): a name, a filter, a layout, a sort, pinned. Kept on the
// server (GET/PUT/DELETE /api/views) so the phone, the desktop and `todo view` share them; the store holds
// them and refetches on the `views` live event.
import { href } from "@/lib/router";
import { SCREEN_VIEW, sortToString } from "@/lib/sort";

/** One section of a view: the items matching `query` (ANDed with the view's filter), at most `cap` shown (0: all). */
export type ViewSection = { name: string; query: string; cap: number };
/** A view record (docs/design-ground-up-ui.md 4.1; magictodo/savedviews.py): the built-ins (`builtin`) and Alex's own, one table. */
export type SavedView = {
  name: string; query: string; layout: "list" | "week" | "month"; sort: string; pinned: boolean; position: number; updated: string;
  /** Its address (#/slug), chord key (g then it), icon name, sections, group facet, header element and the section counted on its pin. */
  slug: string; key: string; icon: string; sections: ViewSection[]; group: string; header: string; badge: string; builtin: boolean;
};
export type ViewsReply = { views: SavedView[] };

/** Where a view opens: the Tasks screen with its filter (layout list), or the calendar (week or month, `v`); `view` names it for the header and "Update view". */
export function viewHref(v: SavedView): string {
  if (v.layout !== "list") return href("cal", null, { ...(v.query.trim() ? { q: v.query } : {}), v: v.layout, view: v.name });
  return href("all", null, { ...(v.query.trim() ? { q: v.query } : {}), view: v.name });
}

/** A view's ref id (`view:<id>`, docs/design-panes.md): its slug, which every view has since F6 (the name only for a copy
 *  cached before it). The address keeps `?view=<name>` for the header; `findView` takes either. */
export const viewRefId = (v: Pick<SavedView, "slug" | "name">): string => v.slug || v.name;
/** The view a `?view=` value or a `view:` ref id names: by slug, then by name. */
export const findView = <V extends Pick<SavedView, "slug" | "name">>(views: V[], key: string | null | undefined): V | undefined =>
  !key ? undefined : views.find((v) => v.slug === key) ?? views.find((v) => v.name === key);

export const sameQuery = (a: string, b: string) => a.trim().replace(/\s+/g, " ") === b.trim().replace(/\s+/g, " ");

/** Alex's own views: what the chip row, sidebar, palette and "Update view" list. The built-ins stay out of those until the
 *  navigation reads them (docs/design-ground-up-ui.md 4.2). */
export const ownViews = (views: SavedView[]) => views.filter((v) => !v.builtin);

const SORT_PREFIX = "mtd.sort.";
/** The per-device sorts of the old app (`mtd.sort.<screen>`), carried into the views once: a screen's choice becomes its view's
 *  sort when that has none, then the device key goes. A screen that is not a view (search) is dropped. `save` answers true
 *  when the server took it; on false the key stays for next time. */
export async function carrySortsOver(views: SavedView[], save: (name: string, patch: { sort: string }) => Promise<boolean>): Promise<string[]> {
  const done: string[] = [];
  let keys: string[] = [];
  try { keys = Object.keys(localStorage).filter((k) => k.startsWith(SORT_PREFIX) && k !== SORT_PREFIX + "subtasks"); } catch { return done; }
  for (const k of keys) {
    const screen = k.slice(SORT_PREFIX.length);
    const slug = SCREEN_VIEW[screen];
    const v = slug ? views.find((x) => x.slug === slug) : undefined;
    let sort = "";
    try { const o = JSON.parse(localStorage.getItem(k) ?? "null"); sort = o ? sortToString({ key: o.key, desc: !!o.desc }) : ""; } catch { /* bad value: drop it */ }
    if (v && sort && !v.sort && !(await save(v.name, { sort }))) continue;
    try { localStorage.removeItem(k); done.push(screen); } catch { /* best-effort */ }
  }
  return done;
}
