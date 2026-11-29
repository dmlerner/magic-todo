// Fold state of the Tasks tree, remembered per device. Alex's own tasks start open (FOLD_KEY: the ones he
// folded); Claude's jobs start folded (OPEN_KEY: the ones he opened), since their subtasks are Claude's
// progress steps, not his to-dos, and filled most of the list (todo n46f).
import { useState } from "react";
import { NEEDS_ALEX, isClaudes } from "@/data/selectors";
import type { Task } from "@/data/types";
import type { EngineRow } from "./engine";

const FOLD_KEY = "mt2.folded";
const OPEN_KEY = "mt2.unfolded";
function loadSet(key: string): Set<string> {
  try { return new Set(JSON.parse(localStorage.getItem(key) ?? "[]")); } catch { return new Set(); }
}
function saveSet(key: string, s: Set<string>) {
  try { localStorage.setItem(key, JSON.stringify([...s])); } catch { /* best-effort */ }
}

/** A job Claude has or had (their subtasks start folded): assigned to Claude, or handed back to Alex with a result or a question. */
const isJob = (t: Task, byId: Map<string, Task>) => isClaudes(t, byId) || t.tags.includes(NEEDS_ALEX) || !!t.assignee_result;

export function useFold(byId: Map<string, Task>) {
  const [folded, setFolded] = useState<Set<string>>(() => loadSet(FOLD_KEY));
  const [opened, setOpened] = useState<Set<string>>(() => loadSet(OPEN_KEY));
  const isOpen = (t: Task) => (isJob(t, byId) ? opened.has(t.id) : !folded.has(t.id));
  const flip = (key: string, set: typeof setFolded) => (id: string) => set((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); saveSet(key, n); return n; });
  const toggle = (t: Task) => (isJob(t, byId) ? flip(OPEN_KEY, setOpened) : flip(FOLD_KEY, setFolded))(t.id);
  /** The rows left after folding: a row under a folded parent is not drawn; `kids` says which rows have children. */
  const visible = (rows: EngineRow[]): { row: EngineRow; kids: boolean }[] => {
    const out: { row: EngineRow; kids: boolean }[] = [];
    let hideBelow = Infinity;
    rows.forEach((row, i) => {
      if (row.depth > hideBelow) return;
      hideBelow = Infinity;
      const kids = (rows[i + 1]?.depth ?? 0) > row.depth;
      out.push({ row, kids });
      if (kids && !isOpen(row.task)) hideBelow = row.depth;
    });
    return out;
  };
  return { isOpen, toggle, visible };
}
