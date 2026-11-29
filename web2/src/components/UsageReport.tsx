// Settings > Usage (MTD-1cgsir): where the Claude quota went and how the app itself is used, from metrics.db
// (magictodo/metrics.py usage_report, GET /api/metrics/usage; `todo metrics usage` prints the same).
// The week's meter is the Claude screen's (components/Usage.tsx); this is the breakdown behind it.
import { ChevronRight } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { request } from "@/data/api";
import { useStore } from "@/data/store";
import { href } from "@/lib/router";
import { cn } from "@/lib/utils";

type Group = { grp: string; calls: number; usd: number; max_ctx: number; avg_peak: number | null; compactions: number };
type Session = { task: string | null; job: string | null; title: string | null; calls: number; usd: number; max_ctx: number; compactions: number; project: string; last: string };
type Screen = { name: string; views: number; devices: number; minutes: number };
type Device = { device: string; requests: number; errors: number; views: number; opens: number; last: string | null };
export type UsageReport = {
  days: number;
  total: { calls: number; usd: number | null; max_ctx: number | null; avg_peak: number | null; compactions: number | null; big_ctx: number | null; minutes: number | null };
  kinds: Group[]; projects: Group[]; sessions: Session[]; screens: Screen[]; devices: Device[];
};

/** What each `claude -p` kind is (metrics.py's docstring), in words. */
const KIND: Record<string, string> = {
  run: "Task runs", reply: "Replies", status: "Status checks", sendback: "Send-backs", route: "Routing", bill: "Billing guesses",
  "job-run": "Jobs", "job-reply": "Job replies", "job-status": "Job status", "backlog-judge": "Backlog judge", nl: "Phrase edits",
  voice: "Voice", "coord-review": "Coordinator reviews", "coord-replay": "Coordinator replays", "coord-intake": "Coordinator intake",
  "chat-search": "Chat find",
};
const SCREEN: Record<string, string> = { today: "Today", all: "Tasks", claude: "Claude", chat: "Chat", settings: "Settings", history: "History", cal: "Calendar", search: "Find", ready: "Ready", blocked: "Blocked", recent: "Recent" };

const usd = (n: number | null | undefined) => (n == null ? "$0" : n >= 100 ? `$${Math.round(n).toLocaleString()}` : `$${n.toFixed(n >= 10 ? 0 : 2)}`);
const tok = (n: number | null | undefined) => (!n ? "0" : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
const share = (p: number) => (p < 0.1 ? "<0.1%" : `~${p.toFixed(p < 10 ? 1 : 0)}%`);
const mins = (m: number) => (m >= 90 ? `${Math.round(m / 60)} h` : `${Math.round(m)} min`);
const ago = (s: string | null, now: number) => {
  if (!s) return "";
  const m = (now - Date.parse(s)) / 60000;
  return m < 2 ? "just now" : m < 90 ? `${Math.round(m)} min ago` : m < 36 * 60 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
};

function Sub({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="px-4 py-3.5">
      <div className="pb-2 text-[12px] font-semibold text-fg-3">{title}</div>
      {children}
    </div>
  );
}

/** A row with a bar under it: share of the biggest row in the list. */
function BarRow({ label, value, sub, frac, to }: { label: ReactNode; value: string; sub?: string; frac: number; to?: string }) {
  const inner = (
    <>
      <div className="flex items-baseline gap-2 text-[13.5px]">
        <span className={cn("min-w-0 flex-1 truncate text-fg", to && "group-hover:underline group-hover:decoration-fg-4 group-hover:underline-offset-4")}>{label}</span>
        <span className="shrink-0 text-right font-medium text-fg tnum">{value}</span>
        {to && <ChevronRight className="size-3.5 shrink-0 self-center text-fg-4 group-hover:text-fg-2" />}
      </div>
      <div className="mt-1 flex items-center gap-3">
        <div className="h-1 min-w-[40px] flex-1 rounded-full bg-white/[0.06]"><div className="h-full rounded-full bg-fg-4" style={{ width: `${Math.max(1, Math.min(100, frac * 100))}%` }} /></div>
        {sub && <span className="max-w-[70%] shrink-0 truncate text-[12px] leading-4 text-fg-3 tnum">{sub}</span>}
      </div>
    </>
  );
  return to ? <a href={to} className="group block py-1">{inner}</a> : <div className="py-1">{inner}</div>;
}

function Groups({ rows, name, ppu }: { rows: Group[]; name: (g: string) => string; ppu?: number }) {
  const shown = rows.filter((r) => r.usd >= 0.01).slice(0, 8);
  const top = shown[0]?.usd || 1;
  if (!shown.length) return <div className="text-[13px] text-fg-3">Nothing yet.</div>;
  return <div>{shown.map((r) => <BarRow key={r.grp} label={name(r.grp)} value={usd(r.usd)} frac={r.usd / top}
    sub={`${r.calls} run${r.calls === 1 ? "" : "s"}${ppu ? `, ${share(r.usd * ppu)}` : ""}`} />)}</div>;
}

function Stat({ label, value }: { label: string; value: string }) {
  return <div className="rounded-lg bg-well px-3 py-2"><div className="text-[17px] font-semibold text-fg tnum">{value}</div><div className="text-[12px] text-fg-3">{label}</div></div>;
}

const DAYS = [7, 30] as const;

/** The Usage card's body (Settings wraps it in its Card). Fetched when shown and when the range changes. */
export function UsageReportBody() {
  const { settings, online } = useStore();
  const [days, setDays] = useState<(typeof DAYS)[number]>(7);
  const [data, setData] = useState<UsageReport | null>(null);
  const [err, setErr] = useState(false);
  useEffect(() => {
    let live = true;
    setErr(false);
    request<UsageReport>("GET", `/metrics/usage?days=${days}`)
      .then((r) => { if (live) { if (r.data) setData(r.data); else setErr(true); } })
      .catch(() => { if (live) setErr(true); });
    return () => { live = false; };
  }, [days, online]);
  const ppu = settings?.quota?.rules.pct_per_usd;
  const now = Date.now();
  const t = data?.total;
  return (
    <div data-testid="usage-report">
      <div className="flex items-center gap-3 px-4 py-3">
        <div className="min-w-0 flex-1 text-[13px] leading-[18px] text-fg-3">
          {t ? <><span className="text-fg">{usd(t.usd)}</span> over {t.calls.toLocaleString()} Claude sessions{ppu && t.usd ? <>, about <span className="text-fg">{Math.round(t.usd * ppu)}%</span> of a week's quota</> : null}.</>
            : err ? "Shown when the server is reachable." : "Loading…"}
        </div>
        <div className="grid shrink-0 grid-flow-col rounded-lg bg-well p-1 shadow-[inset_0_0_0_1px_var(--color-line-strong)]">
          {DAYS.map((d) => (
            <button key={d} type="button" aria-pressed={days === d} onClick={() => setDays(d)} data-testid={`usage-days-${d}`}
              className={cn("h-7 rounded-md px-2.5 text-[13px] font-medium transition-colors pointer-coarse:h-9", days === d ? "bg-fg text-black" : "text-fg-2 hover:text-fg")}>{d} days</button>
          ))}
        </div>
      </div>
      {data && <>
        <Sub title="Cost by kind"><Groups rows={data.kinds} name={(g) => KIND[g] ?? g} ppu={ppu} /></Sub>
        <Sub title="Cost by project"><Groups rows={data.projects} name={(g) => g} ppu={ppu} /></Sub>
        <Sub title="Costliest tasks and jobs">
          {data.sessions.length ? data.sessions.map((s) => (
            <BarRow key={s.task ?? s.job} to={s.task ? href("claude", s.task) : undefined} value={usd(s.usd)} frac={s.usd / (data.sessions[0].usd || 1)}
              label={s.title ?? (s.task ? `Task ${s.task}` : `Job ${s.job}`)}
              sub={`${s.calls > 1 ? `${s.calls} runs, ` : ""}peak ${tok(s.max_ctx)}${s.compactions ? `, ${s.compactions} compacted` : ""}`} />
          )) : <div className="text-[13px] text-fg-3">Nothing yet.</div>}
        </Sub>
        <Sub title="Context">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Stat label="peak context" value={tok(t?.max_ctx)} />
            <Stat label="average peak" value={tok(t?.avg_peak)} />
            <Stat label="compactions" value={String(t?.compactions ?? 0)} />
            <Stat label="sessions over 200k" value={String(t?.big_ctx ?? 0)} />
          </div>
          <div className="mt-2 text-[12px] leading-[17px] text-fg-3">Tokens in a task's context at its largest. Unattended tasks compact at 200k; every turn re-reads the whole context, so big ones cost the most.</div>
        </Sub>
        <Sub title="The app: screens">
          {data.screens.length ? data.screens.map((s) => (
            <BarRow key={s.name} label={SCREEN[s.name] ?? s.name} value={String(s.views)} frac={s.views / (data.screens[0].views || 1)}
              sub={`${s.minutes >= 1 ? `${mins(s.minutes)}, ` : ""}${s.devices} device${s.devices === 1 ? "" : "s"}`} />
          )) : <div className="text-[13px] text-fg-3">No screen views yet.</div>}
          <div className="mt-1 text-[12px] text-fg-3">Views, and time on each screen while the app was in front.</div>
        </Sub>
        <Sub title="The app: devices">
          {data.devices.length ? data.devices.map((d) => (
            <BarRow key={d.device} label={d.device} value={d.requests.toLocaleString()} frac={d.requests / (data.devices[0].requests || 1)}
              sub={[d.opens && `${d.opens} opens`, d.views && `${d.views} views`, d.errors && `${d.errors} errors`, ago(d.last, now)].filter(Boolean).join(", ")} />
          )) : <div className="text-[13px] text-fg-3">No app requests yet.</div>}
          <div className="mt-1 text-[12px] text-fg-3">Requests to the server (scripts left out), app opens and screen views; last seen.</div>
        </Sub>
        <div className="px-4 py-3 text-[12px] leading-[17px] text-fg-4">$ is the API list price of what ran; the plan bills quota in proportion{ppu ? `, about ${ppu}% of a week per $` : ""}. Only sessions this app started are counted. CLI: <code className="font-mono">todo metrics usage --days {days}</code></div>
      </>}
    </div>
  );
}
