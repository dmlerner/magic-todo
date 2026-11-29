// Ranking project folders for Claude (todo p87y): the "Chat with Claude" screen's Project and the task page's
// Folder, both picked in the line since UI 14 (components/LinePicks.tsx). Part of the name, path or letters of
// it ("mtd", "hous auto") puts the best match on top; with nothing typed the folders used most and lately come
// first, from picks on this device plus where Claude's jobs ran (lib/frecency.ts).
import { useMemo } from "react";
import { usePebble } from "@/data/pebble";
import { useStore } from "@/data/store";
import type { PebbleProject } from "@/data/types";
import { bump, frecency, fromTimes } from "@/lib/frecency";
import { rank } from "@/lib/fuzzy";
import { useFrecency } from "@/lib/use-frecency";

const projectKey = (path: string) => `project:${path}`;

/** The shown projects, ranked by `q` and frecency. */
export function useRankedProjects(q: string, limit = 30): PebbleProject[] {
  const { view } = usePebble();
  const { runs } = useStore();
  const fr = useFrecency();
  const projects = useMemo(() => (view?.projects ?? []).filter((p) => !p.hidden && p.path), [view]);
  const ranFrom = useMemo(() => {
    const m = new Map<string, string[]>();
    for (const r of runs) if (r.cwd && r.started) m.set(r.cwd, [...(m.get(r.cwd) ?? []), r.started]);
    return m;
  }, [runs]);
  return useMemo(() => rank(projects, q, (p) => `${p.name} ${p.rel || p.path}`,
    (p) => frecency(projectKey(p.path)) + fromTimes(ranFrom.get(p.path) ?? []), limit), [projects, q, ranFrom, fr, limit]); // eslint-disable-line react-hooks/exhaustive-deps
}

/** Count a pick toward the folder's frecency. */
export const pickedProject = (path: string | null) => { if (path) bump(projectKey(path)); };
