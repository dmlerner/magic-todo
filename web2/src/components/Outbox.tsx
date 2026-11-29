import { useEffect, useState } from "react";
import { ChevronRight, FileText, Mail, MailX, Globe, Printer, Ticket } from "lucide-react";
import { request } from "@/data/api";
import { RowGroup, SectionHeader } from "@/components/Row";
import { cn } from "@/lib/utils";

/** One thing a Claude job did outside this machine (GET /api/outbox, magictodo/outbox.py). */
export type Entry = { time: string; kind: "mail" | "refused" | "page" | "fax" | "ticket"; job: string | null; ok: boolean; title: string; detail: string; reason: string; source: string };
type Reply = { entries: Entry[]; errors: string[] };

const SHOWN = 40;
const ICON = { mail: Mail, refused: MailX, page: Globe, fax: Printer, ticket: Ticket } as const;

function when(iso: string): string {
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return iso;
  const day = t.toDateString() === new Date().toDateString() ? "" : t.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + " ";
  return day + t.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

const NOUN: Record<Entry["kind"], [string, string]> = {
  page: ["page opened", "pages opened"], mail: ["mail sent", "mails sent"], refused: ["refused", "refused"],
  fax: ["fax sent", "faxes sent"], ticket: ["ticket filed", "tickets filed"],
};

/** "142 pages opened, 2 mails sent". */
export function kindsLine(entries: Entry[]): string {
  const n = new Map<Entry["kind"], number>();
  for (const e of entries) n.set(e.kind, (n.get(e.kind) ?? 0) + 1);
  return [...n].sort((a, b) => b[1] - a[1]).map(([k, c]) => `${c} ${(NOUN[k] ?? ["action", "actions"])[c === 1 ? 0 : 1]}`).join(", ");
}

function dayLabel(iso: string): string {
  const t = new Date(iso), now = new Date();
  if (Number.isNaN(t.getTime())) return iso.slice(0, 10);
  if (t.toDateString() === now.toDateString()) return "today";
  if (t.toDateString() === new Date(now.getTime() - 86400000).toDateString()) return "yesterday";
  return t.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

type Group = { key: string; job: string | null; day: string; entries: Entry[] };

/** One job's day of doing things, opening to the rows. */
function OutboxGroup({ g }: { g: Group }) {
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const rows = all ? g.entries : g.entries.slice(0, SHOWN);
  const bad = g.entries.some((e) => e.kind === "refused");
  return (
    <div data-testid="outbox-group" data-job={g.job ?? ""}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex min-h-[52px] w-full items-center gap-3 bg-raised px-4 py-2 text-left hover:bg-[#101013]">
        <ChevronRight className={cn("size-4 shrink-0 text-fg-3 transition-transform duration-150", open && "rotate-90")} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[14.5px] text-fg"><span className="font-medium">{g.job ?? "No job matched"}</span> <span className="ml-1.5 text-fg-3">{kindsLine(g.entries)} {g.day}</span></span>
        </span>
        {bad && <span className="shrink-0 rounded-md bg-well px-1.5 py-0.5 text-[11.5px] text-fg-2">refused</span>}
      </button>
      {open && rows.map((e, i) => <OutboxRow key={i} e={e} />)}
      {open && !all && g.entries.length > SHOWN && (
        <button type="button" onClick={() => setAll(true)} className="block w-full bg-raised px-4 py-3 text-left text-[13px] text-fg-3 hover:text-fg">Show all {g.entries.length}</button>
      )}
    </div>
  );
}

function OutboxRow({ e }: { e: Entry }) {
  const Icon = ICON[e.kind] ?? FileText;
  return (
    <div data-kind={e.kind} data-testid="outbox-row" className="flex items-start gap-3 border-t border-line bg-[#08080a] px-4 py-3">
      <span className={cn("mt-0.5 grid size-7 shrink-0 place-items-center rounded-full", e.kind === "refused" ? "bg-late/12 text-late" : e.ok ? "bg-accent/12 text-accent" : "bg-well text-fg-2")}><Icon className="size-4" /></span>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-3">
          <span className="min-w-0 flex-1 break-words text-[14.5px] text-fg [overflow-wrap:anywhere]">{e.title}</span>
          <span className="shrink-0 text-[12.5px] text-fg-3 tnum">{when(e.time)}</span>
        </div>
        {e.detail && <div className="mt-0.5 break-words text-[13px] text-fg-3 [overflow-wrap:anywhere]">{e.detail}</div>}
        {e.reason && <div className={cn("mt-0.5 text-[12.5px]", "text-fg-3")}>{e.reason}</div>}
        <div className="mt-1 flex gap-1.5 text-[12px] text-fg-3"><span>{e.job ? <>Job <span className="text-fg-2">{e.job}</span></> : "No job matched"}</span><span>{e.source}</span></div>
      </div>
    </div>
  );
}

const GROUPS_SHOWN = 12;

/** What unattended sessions sent, opened, faxed, filed or were refused: a line per job per day
 *  ("blackfriday · 142 pages opened today"), newest first, opening to the rows. */
export function OutboxSection() {
  const [data, setData] = useState<Reply | null>(null);
  const [allGroups, setAllGroups] = useState(false);
  useEffect(() => {
    let live = true;
    const load = () => request<Reply>("GET", "/outbox?limit=300").then((r) => { if (live && r.data) setData(r.data); }).catch(() => {});
    load();
    const id = setInterval(load, 30000);
    return () => { live = false; clearInterval(id); };
  }, []);
  if (!data || (!data.entries.length && !data.errors.length)) return null;
  const by = new Map<string, Group>();
  for (const e of data.entries) {
    const day = dayLabel(e.time), key = `${e.job ?? ""}|${new Date(e.time).toDateString()}`;
    const g = by.get(key) ?? { key, job: e.job, day, entries: [] };
    g.entries.push(e);
    by.set(key, g);
  }
  const groups = [...by.values()];
  const shown = allGroups ? groups : groups.slice(0, GROUPS_SHOWN);
  return (
    <section data-testid="outbox">
      <SectionHeader title="Outbox" count={data.entries.length} />
      <p className="-mt-1 mb-2 text-[12.5px] text-fg-3">What Claude jobs did outside this machine, a line per job per day.</p>
      {data.errors.map((e) => <p key={e} className="mb-2 text-[12.5px] text-fg-2">{e}</p>)}
      <RowGroup>{shown.map((g) => <OutboxGroup key={g.key} g={g} />)}</RowGroup>
      {!allGroups && groups.length > GROUPS_SHOWN && (
        <button type="button" onClick={() => setAllGroups(true)} className="mt-2 text-[13px] text-fg-3 hover:text-fg">Show all {groups.length} days</button>
      )}
    </section>
  );
}
