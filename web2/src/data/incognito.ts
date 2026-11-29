// Incognito chats (docs/chat.md): never written to this device. The offline copy of the list
// (live.ts saveSnapshot) leaves them, and anything under them, out. Steps and chat text are only held in memory.
type Row = { id: string; parent?: string | null; chat?: { incognito?: boolean } | null };

export const isIncognito = (t: { chat?: { incognito?: boolean } | null } | null | undefined): boolean => !!t?.chat?.incognito;

/** The tasks without incognito chats and their descendants. Returns the same array when there are none. */
export function withoutIncognito<T extends Row>(tasks: T[]): T[] {
  const hidden = new Set(tasks.filter(isIncognito).map((t) => t.id));
  if (!hidden.size) return tasks;
  for (let grew = true; grew;) {
    grew = false;
    for (const t of tasks) if (!hidden.has(t.id) && t.parent && hidden.has(t.parent)) { hidden.add(t.id); grew = true; }
  }
  return tasks.filter((t) => !hidden.has(t.id));
}

// --- how long an incognito chat is kept (todo qfg2) ---------------------------------------
/** Minutes idle before the server erases it; null: erased when Alex leaves the chat (the default). */
export type Keep = number | null;
export const KEEP_CHOICES: { value: Keep; label: string }[] = [
  { value: null, label: "When I leave" }, { value: 30, label: "30 min" }, { value: 60, label: "1 hour" }, { value: 1440, label: "1 day" },
];
export const keepOf = (t: { chat?: { keep_min?: number | null } | null } | null | undefined): Keep => {
  const k = t?.chat?.keep_min;
  return typeof k === "number" && k > 0 ? k : null;
};
export const parseKeep = (s: string | null | undefined): Keep => { const n = Number(s); return s && Number.isFinite(n) && n > 0 ? n : null; };
export const keepLabel = (k: Keep): string => KEEP_CHOICES.find((c) => c.value === k)?.label ?? (k ? `${k} min` : "When I leave");
/** What will happen to the chat, for the chat screen. */
export const erasedText = (k: Keep): string => (k === null ? "Erased when you leave" : `Erased after ${k >= 1440 && k % 1440 === 0 ? `${k / 1440} day${k > 1440 ? "s" : ""}` : k >= 60 && k % 60 === 0 ? `${k / 60} h` : `${k} min`} idle`);

// --- erase on leave ------------------------------------------------------------------------
const open = new Map<string, number>();

/** The chat screen for `id` is showing. Returns its cleanup, which says the screen went away: after a
 *  tick (React StrictMode's dev unmount/remount, or a re-render that swaps the screen for the same chat,
 *  mounts it again at once), if no screen for `id` is showing any more and `shouldErase()` still holds,
 *  `erase(id)` runs. Only a real navigation away from that chat id erases it. */
export function enterChat(id: string, shouldErase: () => boolean, erase: (id: string) => void): () => void {
  open.set(id, (open.get(id) ?? 0) + 1);
  return () => {
    open.set(id, (open.get(id) ?? 1) - 1);
    setTimeout(() => {
      if ((open.get(id) ?? 0) > 0) return;
      open.delete(id);
      if (shouldErase()) erase(id);
    }, 0);
  };
}
