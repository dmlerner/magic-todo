// Running a verb from the table on a set of tasks (docs/design-ground-up-ui.md 4.5): the keys, the long-press sheet,
// the bulk bars, the hover button and the swipes all come here, so a verb does the same thing wherever it is given,
// and on a selection of any size with the detail closed. A verb with no value acts at once and is remembered for `.`
// (lib/lastverb.ts); one that takes a value opens the line in Pick mode (or the Snooze dialog), which remembers it
// once the value is chosen.
import { runFor } from "@/data/selectors";
import { useStore, type Store } from "@/data/store";
import type { Priority } from "@/data/types";
import { remember } from "@/lib/lastverb";
import { go } from "@/lib/router";
import { useUI, type PickVerb } from "@/ui-state";
import { PRIORITIES } from "@/verbs";

/** Verbs whose value is asked for in the line (components/LinePicks.tsx). */
const PICKED = new Set<string>(["due", "move", "list", "tags", "block", "priority", "repeat", "reply", "subtask", "rename"]);

/** "priority:high" is the Priority verb with its value (a PRIORITIES stored value, "none" for Normal);
 *  "snooze:2026-11-20" is Snooze with its day. */
export function parseVerb(spec: string): { id: string; value?: string } {
  const i = spec.indexOf(":");   // the value may hold colons itself (a time)
  return i < 0 ? { id: spec } : { id: spec.slice(0, i), value: spec.slice(i + 1) };
}

export function useVerbRun() {
  const ui = useUI();
  const s = useStore();

  /** Run `spec` (a verb id, or "priority:high") on `ids`. Returns false when it did nothing. */
  const run = (spec: string, ids: string[]): boolean => {
    const { id, value } = parseVerb(spec);
    ids = ids.filter((x) => s.task(x));
    if (!ids.length) return false;
    const fromSelection = ui.selected.size > 0;
    const settle = () => { if (fromSelection) ui.clearSelect(); };
    if (s.readOnly && id !== "chat") return false;
    switch (id) {
      case "done": {
        const open = ids.filter((x) => s.task(x)?.status === "open");
        if (!open.length) return false;
        // One task: complete() offers "How long?" on the pill; several: one pill for all.
        if (open.length === 1) s.complete(open[0]); else s.completeMany(open);
        remember("done", (x, st) => st.completeMany(x.filter((y) => st.task(y)?.status === "open")));
        settle();
        return true;
      }
      case "notdone":
        ids.forEach((x) => { if (s.task(x)?.status === "done") s.toggle(x); });
        return true;
      case "snooze": {
        const open = ids.filter((x) => s.task(x)?.status === "open");
        if (!open.length) return false;
        if (value === undefined) { ui.setSnoozeFor(open); return true; }   // the dialog asks for the day
        s.snoozeMany(open, value);   // a day given (the swipe: tomorrow)
        remember("snooze", (x, st) => st.snoozeMany(x, value));
        settle();
        return true;
      }
      case "archive": {
        s.archiveMany(ids);
        remember("archive", (x, st) => st.archiveMany(x));
        if (ui.route.task && ids.includes(ui.route.task)) ui.open(null);
        settle();
        return true;
      }
      case "claude": {
        // Give them all to Claude unless every one is already Claude's: then take them all back.
        const give = ids.some((x) => s.task(x)?.assignee !== "claude");
        const apply = (x: string[], st: Store) => x.forEach((y) => { const t = st.task(y); if (t && (t.assignee === "claude") !== give) void st.edit(y, { assignee: give ? "claude" : null }); });
        apply(ids, s);
        remember("claude", apply);
        settle();
        return true;
      }
      case "seen": case "unseen": {
        const on = id === "seen";
        const apply = (x: string[], st: Store) => x.forEach((y) => { if (runFor(st.runs, y)) st.markSeen(y, on); });
        if (!ids.some((x) => runFor(s.runs, x))) return false;
        apply(ids, s);
        remember(id, apply);
        return true;
      }
      case "chat": {
        // A task's chat opens in the task (docs/design-panes.md 7.2); a chat about a chat keeps the new-chat screen.
        const t = s.task(ids[0]);
        if (t && !t.chat) {
          if (ui.route.task !== t.id) ui.open(t.id);
          ui.requestEdit(t.id, "chat");
        } else go("chat", null, { about: ids[0] });
        return true;
      }
      case "priority":
        if (value !== undefined) {
          const p = (PRIORITIES.find((x) => (x.value ?? "none") === value)?.value ?? null) as Priority;
          s.setPriority(ids, p);
          remember("priority", (x, st) => st.setPriority(x, p));
          settle();
          return true;
        }
        ui.setPick({ verb: "priority", ids });
        return true;
    }
    if (PICKED.has(id)) {
      // Reply goes to Claude's tasks and chats only; rename is one task at a time.
      const target = id === "reply" ? ids.filter((x) => { const t = s.task(x); return !!t && (t.assignee === "claude" || !!t.chat || !!runFor(s.runs, x)); })
        : id === "rename" ? ids.slice(0, 1) : ids;
      if (!target.length) return false;
      ui.setPick({ verb: id as PickVerb, ids: target });
      return true;
    }
    return false;
  };
  return run;
}
