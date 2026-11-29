// `.` repeats the last verb with its value on whatever is selected now (docs/design-ground-up-ui.md 4.5, item 4):
// `d fri Enter` on one task, then `j .` on the next. Every place a verb is applied with its value records it here
// (components/verbRun.ts, the line's picks, the Snooze dialog); keyboard.ts plays it back on the targets. `apply` is
// given the store as it is then, so it never acts on a stale copy.
import type { Store } from "@/data/store";

export type LastVerb = {
  /** The verb's id in the table (verbs.ts). */
  verb: string;
  /** What `.` does: the same verb, with the same value, on these tasks. */
  apply: (ids: string[], store: Store) => void;
};

let last: LastVerb | null = null;

/** Note a verb just used, with its value baked into `apply`. */
export function remember(verb: string, apply: LastVerb["apply"]): void {
  last = { verb, apply };
}

/** The last verb used, if any. */
export const lastVerb = (): LastVerb | null => last;

/** Run the last verb on `ids`; false when there is none or nothing to run it on. */
export function repeatLast(ids: string[], store: Store): boolean {
  if (!last || !ids.length) return false;
  last.apply(ids, store);
  return true;
}
