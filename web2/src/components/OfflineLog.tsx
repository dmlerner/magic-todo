// Settings > Offline log (docs/offline-log.md): the spells this app was offline (logged by data/offlinelog.ts,
// uploaded to POST /api/offline-events), each with the daily job's verdict. "Analyze now" runs the judgment at
// once (POST /api/offline-events/{id}/analyze); the button is there until 7 days after the event's last tap.
import { ChevronRight, CloudOff } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { get, post } from "@/data/api";
import { useStore } from "@/data/store";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export type OfflineEvent = {
  id: string; device: string; started: string; ended: string | null; duration_s: number | null;
  detail: { method?: string; path?: string; failure?: string; via?: string; online?: boolean; visibility?: string; build?: string; ua?: string };
  verdict: "bug" | "not_bug" | "unclear" | null; reason: string | null; analyzed_at: string | null; ticket: string | null;
  analyze_now: boolean; analyzing: boolean;
};

export const lasted = (s: number | null) => (s == null ? "no end seen" : s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`);
const VERDICT: Record<string, string> = { bug: "Bug", not_bug: "Not a bug", unclear: "Unclear" };
const when = (iso: string) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });

function Row({ e, onChange }: { e: OfflineEvent; onChange: (e: OfflineEvent) => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const analyze = async () => {
    setBusy(true);
    try { onChange(await post<OfflineEvent>(`/offline-events/${e.id}/analyze`)); } catch { /* offline: the button stays */ } finally { setBusy(false); }
  };
  const state = e.analyzing ? "Analyzing…" : e.verdict ? VERDICT[e.verdict] : "Not analyzed yet";
  return (
    <div className="px-4 py-3" data-testid="offline-event">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="flex w-full items-start gap-3 text-left">
        <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-well text-fg-2"><CloudOff className="size-[18px]" /></span>
        <span className="min-w-0 flex-1">
          <span className="block text-[15px] text-fg">{when(e.started)}, {lasted(e.duration_s)}</span>
          <span className="mt-0.5 block text-[13px] leading-[18px] text-fg-3">
            {e.device || "device"}, {e.detail.failure ?? "unknown failure"}
            , <span className={cn(e.verdict === "bug" && "text-late")}>{state}</span>
            {e.ticket && <>, <span className="text-fg-2">{e.ticket}</span></>}
          </span>
          {e.reason && !e.analyzing && <span className="mt-0.5 block text-[13px] leading-[18px] text-fg-2">{e.reason}</span>}
        </span>
        <ChevronRight className={cn("mt-2 size-4 shrink-0 text-fg-4 transition-transform", open && "rotate-90")} />
      </button>
      {open && (
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 pl-12 text-[12.5px] text-fg-3">
          <dt>Request</dt><dd className="min-w-0 truncate text-fg-2">{e.detail.method} {e.detail.path || "?"} ({e.detail.via})</dd>
          <dt>Device said</dt><dd className="text-fg-2">{e.detail.online ? "online" : "no network"}, app {e.detail.visibility ?? "?"}</dd>
          <dt>Build</dt><dd className="text-fg-2">{e.detail.build || "?"}</dd>
          {e.ended && <><dt>Back</dt><dd className="text-fg-2">{when(e.ended)}</dd></>}
        </dl>
      )}
      {e.analyze_now && (
        <div className="mt-2 pl-12">
          <Button variant="secondary" size="sm" onClick={analyze} disabled={busy || e.analyzing} data-track="offline-analyze-now">
            {e.analyzing ? "Analyzing…" : "Analyze now"}
          </Button>
        </div>
      )}
    </div>
  );
}

export function OfflineLogBody() {
  const { conn } = useStore();
  const [events, setEvents] = useState<OfflineEvent[] | null>(null);
  const load = useCallback(async () => {
    try { setEvents((await get<{ events: OfflineEvent[] }>("/offline-events?limit=30")).events); } catch { /* offline: keep what is shown */ }
  }, []);
  useEffect(() => { if (conn === "live") void load(); }, [conn, load]);
  const analyzing = !!events?.some((e) => e.analyzing);
  useEffect(() => {
    if (!analyzing) return;
    const h = setInterval(() => void load(), 4000);
    return () => clearInterval(h);
  }, [analyzing, load]);
  if (!events) return <div className="px-4 py-3.5 text-[13px] text-fg-3">{conn === "live" ? "Loading…" : "Needs the server."}</div>;
  if (!events.length) return <div className="px-4 py-3.5 text-[13px] text-fg-3">No offline alerts logged.</div>;
  return <>{events.map((e) => <Row key={e.id} e={e} onChange={(n) => setEvents((all) => all && all.map((x) => (x.id === n.id ? n : x)))} />)}</>;
}
