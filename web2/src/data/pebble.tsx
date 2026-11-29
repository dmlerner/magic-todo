// The Pebble view (MTD-sdk845): every project's open tickets from GET /api/pebble (the server reads
// them with pb and caches them; see magictodo/pebble.py), and answering Ask Alex tickets. Nothing
// here is in the to-do database. Fetched when the app connects, every minute while visible (with
// If-None-Match, so an unchanged view costs a 304), and every 2 s while the server is still reading.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, enc, post, put, request } from "./api";
import { useStore } from "./store";
import type { PebbleAsk, PebbleTicket, PebbleView } from "./types";

const POLL_MS = 60_000;
const BUSY_POLL_MS = 2000; // while the server scans or reads projects

type Pebble = {
  view: PebbleView | null;
  /** Ask Alex tickets, newest first within each project, plus those answered from this device. */
  asks: PebbleAsk[];
  /** How many asks are still waiting (the badges). */
  waiting: number;
  answer: (ask: PebbleAsk, text: string) => Promise<boolean>;
  unanswer: (ask: PebbleAsk) => Promise<void>;
  /** Forget an answered ask (it leaves the list). */
  dismiss: (ask: PebbleAsk) => void;
  saveSettings: (s: Partial<PebbleView["settings"]>) => Promise<boolean>;
  refresh: () => void;
};

const Ctx = createContext<Pebble | null>(null);

export const usePebble = () => {
  const p = useContext(Ctx);
  if (!p) throw new Error("PebbleProvider missing");
  return p;
};
/** Pebble, or null outside PebbleProvider (components/Markdown renders in both). */
export const usePebbleMaybe = () => useContext(Ctx);

const askKey = (project: string, id: string) => `${project}/${id}`;
const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** "Ask Alex (after MyFTB): CA 2022 ..." -> ["CA 2022 ...", "after MyFTB"]. */
export function askTitle(title: string): [string, string | null] {
  const m = /^\s*ask alex\s*(?:\(([^)]*)\))?\s*[:\-–—]?\s*/i.exec(title);
  if (!m) return [title, null];
  const rest = title.slice(m[0].length).trim();
  return [rest ? rest[0].toUpperCase() + rest.slice(1) : title, m[1] ?? null];
}

/** POST /api/pebble/report: a bug report or idea becomes a ticket in a project's Pebble (magictodo/pebble.py `report`). */
export type ReportBody = { text: string; project?: string; folder?: string; kind: "bug" | "task"; priority?: number; context: Record<string, string>; screenshot?: string };
export type FiledTicket = { project: string; path: string; id: string; title: string; type: string; priority: number; screenshot?: string | null };
export const fileReport = async (body: ReportBody) => (await post<{ ticket: FiledTicket }>("/pebble/report", body)).ticket;

export function PebbleProvider({ children }: { children: ReactNode }) {
  const { conn, readOnly, online, notify, setFolders } = useStore();
  const [view, setView] = useState<PebbleView | null>(null);
  // The project folders are the lists with a folder (UI 20): the store files Claude's work under them.
  useEffect(() => { if (view) setFolders(view.projects.filter((p) => p.path).map((p) => ({ key: p.key, path: p.path }))); }, [view, setFolders]);
  const [answered, setAnswered] = useState<Record<string, string>>({});
  const etag = useRef<string | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await request<PebbleView>("GET", "/pebble", { etag: etag.current, timeoutMs: 30000 });
      if (r.status === 304 || !r.data) return;
      etag.current = r.etag;
      setView(r.data);
    } catch { /* offline, or an older server: the view keeps what it has */ }
  }, []);

  const busy = !!view && (view.loading || view.refreshing);
  useEffect(() => {
    if (conn !== "live") return;
    void load();
    const h = setInterval(() => document.visibilityState === "visible" && void load(), busy ? BUSY_POLL_MS : POLL_MS);
    return () => clearInterval(h);
  }, [conn, busy, load]);

  /** Put a ticket the server just wrote into the view. */
  const patchTicket = useCallback((project: string, t: PebbleTicket) => {
    etag.current = null;
    setView((v) => v && {
      ...v,
      projects: v.projects.map((p) => {
        if (p.key !== project) return p;
        const tickets = p.tickets.map((x) => (x.id === t.id ? t : x));
        const counts = { open: 0, in_progress: 0, blocked: 0, asks: 0 };
        for (const x of tickets) { counts[x.status] += 1; counts.asks += x.ask ? 1 : 0; }
        return { ...p, tickets, counts };
      }),
    });
  }, []);

  const guard = useCallback(() => {
    if (!readOnly && online) return true;
    notify({ tone: "error", title: conn === "login" ? "Not signed in" : "Offline: tickets need the server", detail: "Nothing was changed." });
    return false;
  }, [readOnly, online, conn, notify]);

  const unanswer = useCallback(async (ask: PebbleAsk) => {
    if (!guard()) return;
    try {
      const r = await post<{ ticket: PebbleTicket }>(`/pebble/${enc(ask.project.key)}/${enc(ask.id)}/unanswer`);
      patchTicket(ask.project.key, r.ticket);
      setAnswered((m) => { const n = { ...m }; delete n[askKey(ask.project.key, ask.id)]; return n; });
    } catch (e) {
      notify({ tone: "error", title: "Couldn't take the reply back", detail: errText(e) });
    }
  }, [guard, patchTicket, notify]);

  const answer = useCallback(async (ask: PebbleAsk, text: string) => {
    if (!guard()) return false;
    const key = askKey(ask.project.key, ask.id);
    setAnswered((m) => ({ ...m, [key]: text }));
    try {
      const r = await post<{ ticket: PebbleTicket }>(`/pebble/${enc(ask.project.key)}/${enc(ask.id)}/answer`, { text });
      patchTicket(ask.project.key, r.ticket);
      return true;
    } catch (e) {
      setAnswered((m) => { const n = { ...m }; delete n[key]; return n; });
      notify({ tone: "error", title: `Not sent: ${ask.id}`, detail: e instanceof ApiError && e.status === 409 ? `${e.message}. Refreshing.` : errText(e) });
      if (e instanceof ApiError && e.status === 409) void load();
      return false;
    }
  }, [guard, patchTicket, notify, load]);

  const dismiss = useCallback((ask: PebbleAsk) => {
    setAnswered((m) => { const n = { ...m }; delete n[askKey(ask.project.key, ask.id)]; return n; });
  }, []);

  const saveSettings = useCallback(async (s: Partial<PebbleView["settings"]>) => {
    if (!guard()) return false;
    try {
      const v = await put<PebbleView>("/pebble/settings", s);
      etag.current = null;
      setView(v);
      return true;
    } catch (e) {
      notify({ tone: "error", title: "Not saved", detail: errText(e) });
      return false;
    }
  }, [guard, notify]);

  const refresh = useCallback(async () => {
    try {
      const v = await post<PebbleView>("/pebble/refresh");
      etag.current = null;
      setView(v);
    } catch (e) {
      notify({ tone: "error", title: "Couldn't rescan", detail: errText(e) });
    }
  }, [notify]);

  const asks = useMemo<PebbleAsk[]>(() => {
    if (!view) return [];
    const out: PebbleAsk[] = [];
    for (const p of view.projects) {
      if (p.hidden) continue;
      for (const t of p.tickets) {
        const a = answered[askKey(p.key, t.id)];
        if (t.ask || a !== undefined) out.push({ ...t, project: p, answered: a });
      }
    }
    return out;
  }, [view, answered]);

  const value = useMemo<Pebble>(() => ({
    view, asks, waiting: asks.filter((a) => !a.answered).length,
    answer, unanswer, dismiss, saveSettings, refresh: () => void refresh(),
  }), [view, asks, answer, unanswer, dismiss, saveSettings, refresh]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
