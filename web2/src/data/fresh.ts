// Tasks the server has just made for this device (a new chat, todo 3skc) but that the list has not
// caught up with yet. A list fetch that started before the write lands after it and would drop them
// again ("That chat isn't on this list (yet)." for many seconds on a slow phone), so they are laid
// over every list until one arrives that has them, or until they are FRESH_MS old.
import type { ApiTask } from "./map";

export const FRESH_MS = 120_000;

export type Fresh = Map<string, { task: ApiTask; at: number }>;

/** `tasks` plus the fresh ones it lacks. Forgets (in `fresh`) the ones it has and the expired ones. */
export function withFresh(tasks: ApiTask[], fresh: Fresh, now: number): ApiTask[] {
  if (!fresh.size) return tasks;
  const have = new Set(tasks.map((t) => t.id));
  const add: ApiTask[] = [];
  for (const [id, f] of fresh) {
    if (have.has(id) || now - f.at > FRESH_MS) fresh.delete(id);
    else add.push(f.task);
  }
  return add.length ? [...tasks, ...add] : tasks;
}
