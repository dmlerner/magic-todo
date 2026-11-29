// The Projects screen's sort (todo 1b7r). Pure, so web2/tests runs it under node. The choice is kept
// per device in localStorage; the default is Activity: running first, then queued, then most recent.
export type ProjectSortKey = "activity" | "name" | "eta" | "tickets" | "recent";
export const PROJECT_SORTS: { key: ProjectSortKey; label: string }[] = [
  { key: "activity", label: "Activity" }, { key: "name", label: "Name (A-Z)" }, { key: "eta", label: "ETA (soonest)" },
  { key: "tickets", label: "Tickets left" }, { key: "recent", label: "Recently active" },
];
export const PROJECT_SORT_KEY = "mtd.projects.sort";

export type SortableProject = {
  rel: string; running: unknown[]; queued: unknown[]; tickets_left: number; last_active?: string | null;
  eta: { mid_s: number } | null; eta_if_worked: { mid_s: number } | null;
};

const when = (p: SortableProject) => (p.last_active ? Date.parse(p.last_active) || 0 : 0);
const etaS = (p: SortableProject) => (p.eta ?? p.eta_if_worked)?.mid_s ?? Infinity;
const byName = (a: SortableProject, b: SortableProject) => a.rel.localeCompare(b.rel, undefined, { sensitivity: "base" });

export function sortProjects<T extends SortableProject>(rows: T[], key: ProjectSortKey): T[] {
  const cmp: Record<ProjectSortKey, (a: T, b: T) => number> = {
    activity: (a, b) => (+(b.running.length > 0) - +(a.running.length > 0)) || (+(b.queued.length > 0) - +(a.queued.length > 0)) || when(b) - when(a),
    name: byName,
    eta: (a, b) => (etaS(a) === etaS(b) ? 0 : etaS(a) < etaS(b) ? -1 : 1),
    tickets: (a, b) => b.tickets_left - a.tickets_left,
    recent: (a, b) => when(b) - when(a),
  };
  return rows.map((r, i) => [r, i] as const).sort(([a, i], [b, j]) => cmp[key](a, b) || byName(a, b) || i - j).map(([r]) => r);
}

export function readProjectSort(): ProjectSortKey {
  try {
    const v = globalThis.localStorage?.getItem(PROJECT_SORT_KEY);
    return PROJECT_SORTS.some((s) => s.key === v) ? (v as ProjectSortKey) : "activity";
  } catch { return "activity"; }
}
export function saveProjectSort(key: ProjectSortKey): void {
  try { globalThis.localStorage?.setItem(PROJECT_SORT_KEY, key); } catch { /* memory only */ }
}
