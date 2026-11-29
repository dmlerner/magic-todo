// The Claude plan's weekly usage: how much is used, and is it on track to run out before the reset?
// Data: GET /api/settings `usage` (magictodo/usage.py, from the usage monitor; todo task 0e13) and `quota`
// (magictodo/quota.py: the 90% reserve and runaway pauses, todo cpbz; docs/quota.md).
import { AlertTriangle, ChevronDown, ExternalLink, Sparkle } from "lucide-react";
import { useState } from "react";
import { useStore } from "@/data/store";
import type { Quota, QuotaTrip, Usage, UsageStatus } from "@/data/types";
import { clock, daysBetween, weekday } from "@/lib/dates";
import { href } from "@/lib/router";
import { cn } from "@/lib/utils";
import { UsageGraph } from "./UsageGraph";

// Status colours are the app's own: lime fine, amber close, coral over. Every one ships with a word.
const FILL: Record<UsageStatus, string> = { ok: "bg-accent", close: "bg-today", over: "bg-late", blocked: "bg-late", unknown: "bg-fg-4" };
const SOFT: Record<UsageStatus, string> = { ok: "bg-accent/25", close: "bg-today/30", over: "bg-late/30", blocked: "bg-late/30", unknown: "bg-fg-4/30" };
const TEXT: Record<UsageStatus, string> = { ok: "text-accent", close: "text-today", over: "text-late", blocked: "text-late", unknown: "text-fg-3" };
const WORD: Record<UsageStatus, string> = { ok: "On pace", close: "Close", over: "Over pace", blocked: "Out", unknown: "Unknown" };

/** "Max 20x, $200/mo", or null when the plan is unknown. */
export const planLabel = (u: Usage | undefined) =>
  u?.plan ? `${u.plan.name}${u.plan.usd_month != null ? `, $${u.plan.usd_month}/mo` : ""}` : null;

export const quotaAlarm = (u: Usage | undefined) => u?.status === "over" || u?.status === "blocked";

const pct = (n: number | null | undefined) => (n == null ? "?" : n < 10 && n % 1 ? n.toFixed(1) : String(Math.round(n)));

/** "today 3 PM", "Mon 3 PM". */
function when(s: string, now: string): string {
  const d = daysBetween(now.slice(0, 10), s.slice(0, 10));
  return `${d === 0 ? "today" : d === 1 ? "tomorrow" : weekday(s)} ${clock(s)}`;
}

/** The one line that answers "am I on track?". */
export function usageLine(u: Usage, now: string): string {
  const reset = when(u.resets, now);
  switch (u.status) {
    case "blocked": return `Out of quota until ${reset}`;
    case "over": return u.runs_out ? `At this pace it runs out ${when(u.runs_out, now)}, before the ${reset} reset` : `Projected ${pct(u.projected_pct)}% by ${reset}`;
    case "close": return `Projected ${pct(u.projected_pct)}% by the ${reset} reset`;
    case "ok": return `Projected ${pct(u.projected_pct)}% by the ${reset} reset`;
    default: return "No reading from the usage monitor";
  }
}

/** Track = the week's quota. Solid = used, soft = what this week's pace adds by the reset, tick = where an even pace would be now. */
export function UsageBar({ u, className }: { u: Usage; className?: string }) {
  const used = Math.min(100, u.used_pct ?? 0);
  const proj = Math.min(100, Math.max(used, u.projected_pct ?? used));
  return (
    <div className={cn("relative h-2 rounded-full bg-white/[0.07]", className)} role="img"
      aria-label={`${pct(u.used_pct)}% of the week's Claude quota used, ${pct(u.projected_pct)}% projected at the reset; the tick is an even pace`}
      title={`${pct(u.used_pct)}% used, ${pct(u.projected_pct)}% projected at the reset, tick: even pace`}>
      <div className={cn("absolute inset-y-0 left-0 rounded-full", SOFT[u.status])} style={{ width: `${proj}%` }} />
      <div className={cn("absolute inset-y-0 left-0 rounded-full", FILL[u.status])} style={{ width: `${used}%` }} />
      <div className="absolute -inset-y-[3px] w-[2px] -translate-x-1/2 rounded-full bg-fg-2" style={{ left: `${Math.min(100, u.elapsed_pct)}%` }} />
    </div>
  );
}

/** Plain external link to the activity dashboard (tailnet, plain HTTP): opens in a new tab / the browser, never embedded. */
export function DashLink({ className }: { className?: string }) {
  return (
    <a href="http://d/dash" target="_blank" rel="noopener" data-testid="dash-link" title="Open the activity dashboard (d/dash)"
      className={cn("inline-flex items-center gap-1.5 text-[12.5px] text-fg-3 hover:text-fg-2", className)}>
      <ExternalLink className="size-3.5" />Activity dashboard
    </a>
  );
}

/** A runaway-spend pause waiting for Alex (quota.py): one line and the two answers. */
function TripRow({ t }: { t: QuotaTrip }) {
  const { answerQuota } = useStore();
  const [busy, setBusy] = useState(false);
  const answer = async (v: "approve" | "stop") => { setBusy(true); await answerQuota(t.key, v); setBusy(false); };
  return (
    <li data-testid="quota-trip" className="rounded-lg border border-line bg-well px-3 py-2">
      <div className="text-fg-2"><span className="font-medium text-fg">{t.title || t.key}</span> paused: {t.why}.</div>
      <div className="mt-1.5 flex gap-2">
        <button type="button" disabled={busy} onClick={() => void answer("approve")} data-testid="quota-approve"
          className="rounded-md bg-accent/20 px-2.5 py-1 text-[12.5px] font-medium text-accent hover:bg-accent/30 disabled:opacity-50">
          Approve more</button>
        <button type="button" disabled={busy} onClick={() => void answer("stop")} data-testid="quota-stop"
          className="rounded-md bg-white/[0.06] px-2.5 py-1 text-[12.5px] text-fg-2 hover:bg-white/[0.1] disabled:opacity-50">Stop it</button>
      </div>
    </li>
  );
}

/** What the quota owner says: a pause waiting for Alex first, then the hold (if any), then the rules in one line. */
function QuotaPart({ q }: { q: Quota }) {
  const pending = q.trips.filter((t) => t.status === "pending");
  const r = q.rules;
  return (
    <div data-testid="usage-quota" className="grid gap-1.5">
      {pending.length > 0 && <ul className="grid gap-1.5">{pending.map((t) => <TripRow key={t.key} t={t} />)}</ul>}
      {q.hold && <div className="text-fg-2">Managed work is paused: {q.hold}.</div>}
      <div>Claude jobs, the backlog and queued tasks stop starting at {q.reserve_pct}% of the week; the last {100 - q.reserve_pct}% is yours.
        One task over ${r.task_usd} (~{pct(r.task_pct)}%), or ${r.burn_usd} in {r.burn_h} h, or a job over ${r.job_usd} in a day is paused until you approve it.</div>
    </div>
  );
}

/** Claude screen: the meter, the answer, and (open) where this week's use came from. */
export function UsageCard({ className, open: forced, onToggle }: { className?: string; open?: boolean; onToggle?: () => void }) {
  const { settings, now } = useStore();
  const u = settings?.usage;
  const [open, setOpen] = useState<boolean | null>(null);
  if (!u) return null;
  const q = settings?.quota;
  const tripped = !!q?.trips.some((t) => t.status === "pending");
  const shown = forced ?? open ?? (u.status !== "ok" || tripped || !!q?.hold);
  const app = u.app;
  return (
    <section data-testid="usage" data-status={u.status} className={cn("rounded-xl border border-line bg-raised px-4 py-3.5", className)}>
      <button type="button" onClick={() => (onToggle ? onToggle() : setOpen(!shown))} aria-expanded={shown} className="block w-full text-left">
        <div className="flex items-baseline gap-2">
          <span className="text-[13px] font-medium text-fg-2">Claude this week</span>
          <span className="inline-flex items-center gap-1 text-[12px] font-semibold text-fg-2">
            {(u.status === "over" || u.status === "blocked" || u.status === "close") && <AlertTriangle className={cn("size-3.5", TEXT[u.status])} />}{WORD[u.status]}
          </span>
          <span className="ml-auto text-[22px] font-semibold leading-none tracking-[-0.02em] text-fg tnum">{pct(u.used_pct)}<span className="text-[14px] text-fg-3">%</span></span>
          <ChevronDown className={cn("size-4 self-center text-fg-3 transition-transform", shown && "rotate-180")} />
        </div>
        {u.plan && <div data-testid="usage-plan" className="text-[12px] text-fg-3">
          {u.plan.name} plan{u.plan.usd_month != null ? `, $${u.plan.usd_month}/month` : ""}
          {(u.plan.stale || u.plan.source === "login") && <span data-testid="usage-plan-stale" className="text-fg-2">, from the last login, may be out of date</span>}</div>}
        {u.used_pct != null && <UsageBar u={u} className="mt-3" />}
        <div className="mt-2.5 text-[13px] leading-[18px] text-fg-2" data-testid="usage-line">{usageLine(u, now)}</div>
      </button>
      {shown && (
        <div className="mt-3 grid grid-cols-1 gap-2 border-t border-line pt-3 text-[12.5px] leading-[18px] text-fg-3">
          {u.history && u.history.points.length > 0 && <UsageGraph u={u} reservePct={q?.reserve_pct ?? 90} />}
          {/* No "week N% through" here: next to the projection it read as a second, rival % (todo task syk2).
              Every % on this card is a share of the quota; the week's progress is the tick, and a time. */}
          <div>Resets {when(u.resets, now)}. The tick on the bar, and the dashed diagonal on the graph, is an even pace: while used stays under it, the quota lasts the week.
            {u.five_hour && <> 5-hour window: {pct(u.five_hour.used_pct)}%{u.five_hour.runs_out ? `, runs out ${when(u.five_hour.runs_out, now)}` : ""}.</>}</div>
          {app && app.calls > 0 && (
            <div data-testid="usage-app">
              <div className="text-fg-2">Tasks from this app, by project: {app.pct != null ? `~${pct(app.pct)}% of the quota, ` : ""}{app.calls} calls, ${Math.round(app.usd)} API-equivalent</div>
              <ul className="mt-1 grid grid-cols-1 gap-0.5">
                {app.by_project.map((p) => (
                  <li key={p.project} className="flex gap-2 tnum"><span className="min-w-0 flex-1 truncate">{p.project}</span>
                    <span>{p.pct != null ? `~${pct(p.pct)}%` : ""}</span><span className="w-12 text-right">${Math.round(p.usd)}</span></li>
                ))}
              </ul>
              <div className="mt-1">The rest is sessions you run yourself.</div>
            </div>
          )}
          {q && <QuotaPart q={q} />}
          {settings?.pace?.enabled && <div>Pace (for your information; holds nothing): {settings.pace.reason}.</div>}
          <div className={cn(u.stale && "text-fg-2")}>{u.age_min == null ? "" : `Read ${u.age_min < 1 ? "just now" : u.age_min < 90 ? `${u.age_min} min ago` : `${Math.round(u.age_min / 60)} h ago`}`}
            {u.stale ? " (the usage monitor may be down)" : ""}. Projection: this week's average pace carried to the reset.</div>
        </div>
      )}
      <DashLink className="mt-3" />
    </section>
  );
}

const OPEN_KEY = "magictodo:usage-open";
const readOpen = () => { try { return localStorage.getItem(OPEN_KEY) === "1"; } catch { return false; } };

/** The Claude view's header element (docs/design-ground-up-ui.md 4.8): one line, "48 % of the week used, on pace",
 *  which opens to the card and stays the way Alex last left it (on this device). */
export function UsageHeader({ className }: { className?: string }) {
  const { settings } = useStore();
  const u = settings?.usage;
  const [open, setOpen] = useState(readOpen);
  if (!u) return null;
  const toggle = () => { setOpen(!open); try { localStorage.setItem(OPEN_KEY, open ? "0" : "1"); } catch { /* best-effort */ } };
  if (open) return <UsageCard className={className} open onToggle={toggle} />;
  return (
    <button type="button" onClick={toggle} aria-expanded={false} data-testid="usage-line-head" data-status={u.status}
      className={cn("flex min-h-10 w-full items-center gap-2 rounded-lg px-1 text-left text-[13.5px] text-fg-2 hover:text-fg", className)}>
      <span className={cn("size-2 shrink-0 rounded-full", FILL[u.status])} />
      <span className="min-w-0 flex-1 truncate">{u.used_pct == null ? "No reading from the usage monitor" : <><span className="tnum text-fg">{pct(u.used_pct)} %</span> of the week used, <span>{WORD[u.status].toLowerCase()}</span></>}</span>
      <ChevronDown className="size-4 shrink-0 text-fg-3" />
    </button>
  );
}

/** Desktop sidebar: one glanceable line that opens the Claude screen. */
export function UsageMini({ className }: { className?: string }) {
  const { settings } = useStore();
  const u = settings?.usage;
  if (!u || u.used_pct == null) return null;
  return (
    <a href={href("claude")} data-testid="usage-mini" className={cn("block rounded-lg px-2.5 py-2 hover:bg-white/[0.04]", className)}
      title={`Claude plan${planLabel(u) ? ` (${planLabel(u)})` : ""}, this week`}>
      <div className="flex items-center gap-2 text-[12px] text-fg-3">
        <Sparkle className="size-3.5 text-fg-3" />
        <span className="text-fg-2 tnum">{pct(u.used_pct)}%</span>
        <span className="tnum">→ {pct(u.projected_pct)}% at reset</span>
        <span className="ml-auto font-medium text-fg-2">{WORD[u.status]}</span>
      </div>
      <UsageBar u={u} className="mt-1.5 h-1.5" />
    </a>
  );
}
