import { AlarmClock, CalendarDays, Check, CircleDashed, ListChecks, Moon, Repeat2, Sparkle, Square } from "lucide-react";
import type { ReactNode } from "react";
import { dueInfo, repeatLabel, repeatShort, type DueInfo } from "@/lib/dates";
import { cn } from "@/lib/utils";
import type { RunStatus, Task } from "@/data/types";

/** Pill used for every status-like label. Tone sets the hue; nothing else does. */
export function Pill({ tone = "neutral", children, className, icon }: { tone?: "late" | "today" | "claude" | "repeat" | "accent" | "neutral"; children: ReactNode; className?: string; icon?: ReactNode }) {
  const tones = {
    late: "bg-late/14 text-late",
    today: "bg-white/[0.06] text-fg-2",
    claude: "bg-white/[0.06] text-fg-2",
    repeat: "bg-white/[0.06] text-fg-2",
    accent: "bg-white/[0.06] text-fg-2",
    neutral: "bg-white/[0.06] text-fg-2",
  };
  return (
    <span className={cn("inline-flex h-[22px] shrink-0 items-center gap-1 rounded-full px-2 text-[12px] font-medium leading-none tnum [&_svg]:size-3", tones[tone], className)}>
      {icon}
      {children}
    </span>
  );
}

/** Due text with lateness. `pill` for overdue on lists; plain coloured text elsewhere. */
export function DueBadge({ task, now, long, className }: { task: Pick<Task, "due">; now: string; long?: boolean; className?: string }) {
  const d: DueInfo = dueInfo(task, now);
  if (d.kind === "none") return null;
  if (d.kind === "late") return <Pill tone="late" className={className} icon={<AlarmClock />}>{long ? d.label : d.short}</Pill>;
  return (
    <span className={cn("inline-flex items-center gap-1 text-[13px] tnum [&_svg]:size-3.5", d.kind === "today" ? "text-today" : "text-fg-3", className)}>
      {long && <CalendarDays />}
      {long ? d.label : d.short}
    </span>
  );
}

export function RepeatBadge({ every, long, className }: { every: string; long?: boolean; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1 text-[13px] text-fg-3 tnum [&_svg]:size-3.5", className)} title={repeatLabel(every)}>
      <Repeat2 />
      {long ? repeatLabel(every) : repeatShort(every)}
    </span>
  );
}

export function ProgressBadge({ done, total, className }: { done: number; total: number; className?: string }) {
  if (!total) return null;
  return (
    <span className={cn("inline-flex items-center gap-1 text-[13px] tnum [&_svg]:size-3.5", "text-fg-3", className)}>
      <ListChecks />
      {done}/{total}
    </span>
  );
}

export function SnoozedBadge({ until, label }: { until: string; label: string }) {
  return <span className="inline-flex items-center gap-1 text-[13px] text-fg-3 [&_svg]:size-3.5" data-until={until}><Moon />{label}</span>;
}

const RUN_LABEL: Record<RunStatus, string> = { running: "Running", queued: "Queued", waiting: "Needs you", done: "Done", failed: "Failed", stopped: "Stopped" };

export function RunPill({ status, children }: { status: RunStatus; children?: ReactNode }) {
  if (status === "running")
    return (
      <Pill tone="claude" icon={<span className="size-1.5 rounded-full bg-claude animate-pulse-dot" />}>
        {RUN_LABEL.running}{children && <span className="text-fg-3">{children}</span>}
      </Pill>
    );
  if (status === "waiting") return <Pill tone="today" icon={<Sparkle />}>{RUN_LABEL.waiting}{children}</Pill>;
  if (status === "queued") return <Pill tone="neutral" icon={<CircleDashed />}>{children ?? RUN_LABEL.queued}</Pill>;
  if (status === "done") return <Pill tone="accent" icon={<Check />}>{RUN_LABEL.done}{children}</Pill>;
  if (status === "stopped") return <Pill tone="neutral" icon={<Square className="fill-current" />}>{RUN_LABEL.stopped}{children}</Pill>;
  return <Pill tone="neutral">{RUN_LABEL.failed}</Pill>;
}

/** Claude's mark: a four-point spark in violet. Spins slowly while running. */
export function ClaudeMark({ running, size = 18, className }: { running?: boolean; size?: number; className?: string }) {
  return (
    <span className={cn("relative grid shrink-0 place-items-center rounded-full bg-claude/12 text-claude", className)} style={{ width: size + 14, height: size + 14 }}>
      <Sparkle style={{ width: size, height: size }} className={cn(running && "motion-safe:animate-[spin_6s_linear_infinite]")} fill="currentColor" strokeWidth={1.5} />
      {running && <span className="absolute -right-0.5 -top-0.5 size-2.5 rounded-full border-2 border-canvas bg-claude animate-pulse-dot" />}
    </span>
  );
}
