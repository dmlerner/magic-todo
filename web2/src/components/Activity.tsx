// A Claude run as a timeline (README "The runs API": steps), the "Now" card that shows what
// Claude is doing this minute, and the list of files a run produced.
import {
  AlertTriangle, ArrowUpRight, BookOpen, Bot, ChevronDown, CircleCheck, CircleX, Download, ExternalLink, FilePen, FileText, Globe, Hand, ListTodo,
  Lightbulb, Loader, Maximize2, MessageSquare, Mic, Play, Search, ShieldCheck, Square, SquareTerminal, Trash2, User,
} from "lucide-react";
import { useState, type ComponentType } from "react";
import { enc } from "@/data/api";
import { useStore } from "@/data/store";
import type { Artifact, RunFile, RunReply, Step } from "@/data/types";
import { ago, clock24 } from "@/lib/dates";
import { cn } from "@/lib/utils";
import { downloadUrl, isMobile, viewAs } from "@/lib/artifacts";
import { REVIEW_FOLD, reviewLook, reviewOf, type ReviewTone } from "@/lib/review";
import { ArtifactViewer, DriveIcon, openKind } from "./ArtifactViewer";
import { Markdown } from "./Markdown";

type Icon = ComponentType<{ className?: string }>;

const TOOL_ICON: Record<string, Icon> = {
  WebSearch: Search, WebFetch: Globe, Read: FileText, Write: FilePen, Edit: FilePen, MultiEdit: FilePen, NotebookEdit: FilePen,
  Bash: SquareTerminal, Grep: Search, Glob: Search, Agent: Bot, Task: Bot, todo: ListTodo,
};

/** The tool's name as shown: a Bash call to bin/todo is "todo" (it is the job's progress). */
export const toolName = (s: Step) => (s.data.tool === "Bash" && /^\$ (\S*\/)?todo\b/.test(s.summary) ? "todo" : s.data.tool ?? "Tool");

/** A tool step's line without the words its label already says ("Fetch", "Search:", "Read" ...). */
export function toolLine(s: Step, keepPrompt = false): string {
  const t = s.data.tool ?? "";
  const strip: Record<string, RegExp> = {
    WebFetch: /^Fetch /, WebSearch: /^Search: /, Read: /^Read /, Write: /^Write /, Edit: /^Edit /, MultiEdit: /^Edit /,
    Agent: /^Agent: /, Task: /^Agent: /, Bash: keepPrompt ? /^$/ : /^\$ /,
  };
  return strip[t] ? s.summary.replace(strip[t], "") : s.summary;
}

const isPending = (s: Step) => s.kind === "tool" && s.data.ok === undefined;

/** Steps worth a line: a text step that repeats the result word for word is dropped (the result
 *  step says it). */
export const visibleSteps = (steps: Step[]) => steps.filter((s) => !(s.kind === "text" && s.data.final));

const REVIEW_TONE: Record<ReviewTone, string> = {
  quiet: "border-line-strong bg-well text-fg-3", claude: "border-claude/25 bg-claude/10 text-claude", today: "border-today/30 bg-today/10 text-today",
};

function kindOf(s: Step): { icon: Icon; label: string; tone: string } {
  const review = reviewOf(s);
  if (review) { const l = reviewLook(review); return { icon: ShieldCheck, label: l.label, tone: REVIEW_TONE[l.tone] }; }
  switch (s.kind) {
    case "tool": return { icon: TOOL_ICON[toolName(s)] ?? SquareTerminal, label: toolName(s), tone: "border-line-strong bg-canvas text-fg-2" };
    case "text": return { icon: MessageSquare, label: s.data.sub ? "Claude, subagent" : "Claude", tone: "border-line bg-well text-claude" };
    case "thinking": return { icon: Lightbulb, label: s.data.sub ? "Thinking, subagent" : "Thinking", tone: "border-line-strong bg-well text-fg-3" };
    case "message": return { icon: User, label: "You", tone: "border-line bg-well text-fg-2" };
    case "start": return { icon: Play, label: s.turn ? "Reply" : "Run", tone: "border-line-strong bg-well text-fg-3" };
    case "result":
      return s.data.status === "needs-alex"
        ? { icon: Hand, label: "Handed back", tone: "border-line bg-well text-today" }
        : { icon: CircleCheck, label: "Finished", tone: "border-line bg-well text-accent" };
    default:
      return s.data.stopped
        ? { icon: Square, label: "Stopped", tone: "border-line-strong bg-well text-fg-2" }   // Alex's Stop: not a failure
        : { icon: AlertTriangle, label: "Problem", tone: "border-line bg-well text-late" };
  }
}

const secs = (ms: number | null | undefined) => (ms == null ? null : ms < 60000 ? `${Math.max(1, Math.round(ms / 1000))}s` : `${Math.floor(ms / 60000)}m ${Math.round((ms % 60000) / 1000)}s`);

function prettyInput(s: Step): string | null {
  const raw = s.data.input;
  if (!raw) return null;
  try {
    const o = JSON.parse(raw) as Record<string, unknown>;
    const parts = Object.entries(o).filter(([k]) => k !== "description").map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`);
    return parts.join("\n");
  } catch {
    return raw; // clipped at 400 chars by the server: not JSON any more
  }
}

const REPLY_STATE: Record<RunReply["status"], string> = { queued: "Queued: Claude picks it up in a moment", running: "Claude is on it", done: "", failed: "Not sent: send it again", stopped: "Stopped by you" };

/** One step of a Claude run, as a timeline item. `live` marks the newest step of a running job. */
export function ActivityItem({ step, live, running, last, reply }: { step: Step; live?: boolean; running?: boolean; last?: boolean; reply?: RunReply }) {
  const [open, setOpen] = useState(false);
  const k = kindOf(step);
  const pending = isPending(step) && !!running;
  const failed = step.kind === "tool" && step.data.ok === false;
  const input = step.kind === "tool" ? prettyInput(step) : null;
  const review = reviewOf(step);
  const look = review ? reviewLook(review) : null;
  const longText = !review && (step.kind === "text" || step.kind === "thinking") && (step.data.text ?? "").trim() !== step.summary.trim();
  const longResult = step.kind === "result" && (step.data.text ?? "").trim() !== step.summary.trim();
  const expandable = step.kind === "tool" ? !!(input || step.data.output) : longText || longResult;
  const meta = step.kind === "result" ? [secs(step.data.duration_ms), step.data.cost_usd != null ? `$${step.data.cost_usd.toFixed(2)}` : null].filter(Boolean).join(", ") : "";

  return (
    <li className="relative flex gap-3" data-step={step.id} data-kind={step.kind}>
      {!last && <span className="absolute bottom-0 left-[13px] top-8 w-px bg-line-strong" aria-hidden />}
      <span className={cn("relative z-[1] mt-0.5 grid size-[27px] shrink-0 place-items-center rounded-full border [&_svg]:size-[14px]", k.tone, live && "border-claude/60 animate-pulse-dot")}>
        {pending ? <Loader className="animate-spin text-claude" /> : <k.icon />}
      </span>
      <div className={cn("min-w-0 flex-1 pb-5", step.data.sub && "opacity-75")}>
        <div className="flex items-baseline gap-2">
          <span className="text-[12px] font-medium text-fg-3">{k.label}</span>
          <span className="text-[11px] text-fg-4 tnum">{clock24(step.time)}</span>
          {step.kind === "tool" && step.data.ok && <CircleCheck className="size-3 self-center text-accent/70" aria-label="worked" />}
          {failed && <CircleX className="size-3 self-center text-late" aria-label="failed" />}
          {meta && <span className="text-[11.5px] text-fg-4 tnum">{meta}</span>}
        </div>
        {step.kind === "tool" ? (
          <button type="button" disabled={!expandable} onClick={() => setOpen((o) => !o)} aria-expanded={open} className="group mt-0.5 flex max-w-full items-start gap-1 text-left disabled:cursor-default">
            <span className={cn("break-words font-mono text-[12.5px] leading-[19px] [overflow-wrap:anywhere]", pending ? "shimmer-text" : "text-fg-2")}>{toolLine(step, true)}</span>
            {expandable && <ChevronDown className={cn("mt-0.5 size-3.5 shrink-0 text-fg-4 transition-transform group-hover:text-fg-2", open && "rotate-180")} />}
          </button>
        ) : step.kind === "message" ? (
          <div className="mt-1 rounded-lg rounded-tl-sm bg-well px-3 py-2 text-[14.5px] leading-[21px] text-fg shadow-[inset_0_0_0_1px_var(--color-line)]">
            <Markdown breaks className="break-words text-[14.5px] leading-[21px] text-fg">{step.data.text ?? step.summary ?? ""}</Markdown>
            {reply && REPLY_STATE[reply.status] && (
              <p className={cn("mt-1 text-[12px]", reply.status === "failed" ? "text-fg-2" : "text-fg-3")}>
                {reply.status === "queued" && running ? "Queued: Claude reads it when this turn ends" : REPLY_STATE[reply.status]}
              </p>
            )}
          </div>
        ) : look ? (
          <ReviewBody look={look} />
        ) : (
          <button type="button" disabled={!expandable} onClick={() => setOpen((o) => !o)} aria-expanded={open} className="group mt-0.5 flex max-w-full items-start gap-1 text-left disabled:cursor-default">
            <span className={cn("break-words text-[14.5px] leading-[22px] [overflow-wrap:anywhere]",
              step.kind === "start" ? "text-fg-3" : step.kind === "error" && !step.data.stopped ? "text-fg-2" : live ? "text-fg" : "text-fg-2")}>
              {step.summary}
              {step.kind === "start" && step.data.cwd && <span className="block font-mono text-[11.5px] leading-[17px] text-fg-4">{shortPath(step.data.cwd)}</span>}
            </span>
            {expandable && <ChevronDown className={cn("mt-1 size-3.5 shrink-0 text-fg-4 transition-transform group-hover:text-fg-2", open && "rotate-180")} />}
          </button>
        )}
        {open && step.kind === "tool" && (
          <div className="mt-2 grid gap-1.5 animate-fade-up">
            {input && <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-canvas p-2.5 font-mono text-[11.5px] leading-[17px] text-fg-3">{input}</pre>}
            {step.data.output && <pre className={cn("max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg border bg-raised p-2.5 font-mono text-[12px] leading-[18px]", "border-line text-fg-2")}>{step.data.output}</pre>}
          </div>
        )}
        {open && (longText || longResult) && (
          <div className="mt-2 rounded-lg border border-line bg-canvas p-3 animate-fade-up"><Markdown className="text-[14px]">{step.data.text ?? ""}</Markdown></div>
        )}
      </div>
    </li>
  );
}

/** A review step's words: the verdict and reason, then what the reviewer told Claude (send-back) or still
 *  wants (follow-up), folded when long. */
export function ReviewBody({ look, className }: { look: ReturnType<typeof reviewLook>; className?: string }) {
  const [open, setOpen] = useState(false);
  const long = (look.message?.length ?? 0) > REVIEW_FOLD;
  return (
    <div className={cn("mt-0.5 grid gap-1", className)} data-testid="review" data-tone={look.tone} data-applied={look.applied}>
      <span className={cn("break-words text-[14.5px] leading-[22px] [overflow-wrap:anywhere]", look.tone === "today" ? "text-today" : look.tone === "claude" ? "text-fg-2" : "text-fg-3")}>{look.text}</span>
      {look.message && (
        <button type="button" disabled={!long} onClick={() => setOpen((o) => !o)} aria-expanded={open} data-testid="review-message"
          className="group flex max-w-full items-start gap-1 text-left disabled:cursor-default">
          <span className={cn("break-words text-[13.5px] leading-[20px] text-fg-3 [overflow-wrap:anywhere]", long && !open && "line-clamp-2")}>
            {look.said === "Sent back" ? "To Claude: " : "Still to do: "}{look.message}
          </span>
          {long && <ChevronDown className={cn("mt-1 size-3.5 shrink-0 text-fg-4 transition-transform group-hover:text-fg-2", open && "rotate-180")} />}
        </button>
      )}
    </div>
  );
}

/** The run as a timeline, newest at the bottom. Long runs show the last `tail` steps with
 *  "n earlier steps". */
export function ActivityFeed({ steps, running, replies = [], tail = 8, className }: { steps: Step[]; running?: boolean; replies?: RunReply[]; tail?: number; className?: string }) {
  const [all, setAll] = useState(false);
  const shown = visibleSteps(steps);
  const hidden = all ? 0 : Math.max(0, shown.length - tail);
  const list = shown.slice(hidden);
  const liveAt = list.findLastIndex((s) => !reviewOf(s)); // a review step is not what Claude is doing
  const replyOf = (s: Step) => (s.kind === "message" ? replies.find((r) => r.id === s.data.reply) : undefined);
  return (
    <div className={className}>
      {hidden > 0 && (
        <button type="button" onClick={() => setAll(true)} className="mb-3 ml-[39px] inline-flex h-8 items-center gap-1.5 rounded-md px-2 text-[13px] text-fg-3 hover:bg-white/[0.05] hover:text-fg pointer-coarse:h-10">
          <ChevronDown className="size-3.5" />{hidden} earlier {hidden === 1 ? "step" : "steps"}
        </button>
      )}
      <ol className="relative" data-testid="activity">
        {list.map((s, i) => (
          <ActivityItem key={s.id} step={s} reply={replyOf(s)} last={i === list.length - 1}
            running={running} live={running && i === liveAt} />
        ))}
      </ol>
    </div>
  );
}

/** "~/x/y" for paths in the home folder; the last two parts with "…/" when it is long. */
export function shortPath(p: string, max = 48): string {
  const home = p.replace(/^\/home\/[^/]+/, "~");
  if (home.length <= max) return home;
  const parts = home.split("/");
  return `…/${parts.slice(-2).join("/")}`;
}

const size = (n: number) => (n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB` : `${(n / 1048576).toFixed(1)} MB`);

export const fileUrl = (task: string, f: RunFile) => `/api/tasks/${enc(task)}/file?path=${enc(f.path)}`;

/** Files a run produced, newest first; each opens (inline) in a new tab. */
export function FileList({ task, files, now, max = 12 }: { task: string; files: RunFile[]; now: string; max?: number }) {
  const [all, setAll] = useState(false);
  const list = all ? files : files.slice(0, max);
  return (
    <div className="border-y border-line [&>*+*]:border-t [&>*+*]:border-line" data-testid="files">
      {list.map((f) => (
        <a key={f.path} href={fileUrl(task, f)} target="_blank" rel="noopener" title={f.path}
          className="group flex min-h-[48px] items-center gap-3 px-4 py-2 transition-colors hover:bg-[#0f0f12] pointer-coarse:min-h-[56px]">
          <FileText className="size-[18px] shrink-0 text-fg-3" />
          <span className="min-w-0 flex-1">
            <span className="block truncate font-mono text-[13px] text-fg">{f.rel ?? shortPath(f.path)}</span>
            <span className="flex gap-1.5 text-[12px] text-fg-3 tnum"><span>{size(f.size)}</span><span>{ago(f.modified, now)}</span></span>
          </span>
          <Download className="size-4 shrink-0 text-fg-4 transition-colors group-hover:text-fg-2" />
        </a>
      ))}
      {files.length > list.length && (
        <button type="button" onClick={() => setAll(true)} className="flex h-11 w-full items-center justify-center text-[13px] text-fg-3 hover:text-fg">
          {files.length - list.length} more
        </button>
      )}
    </div>
  );
}

const isImage = (a: Artifact) => !!a.mime?.startsWith("image/");
const isAudio = (a: Artifact) => !!a.mime?.startsWith("audio/");
const artSize = (n: number | null) => (n == null ? "" : size(n));

/** The deliverables a session reported (ARTIFACT: lines), tappable (tasks sgax, snz4): Markdown and
 *  text files, pictures and videos open in the app's viewer, PDFs and links in a new tab (a PDF on
 *  the phone: its Drive page), anything else (Word, Excel ...) on its Google Drive page, which the
 *  phone opens in the Drive app; every file also has a Download button and a Drive button. `task`: the page's task; a deliverable of one of its subtasks says which. A file
 *  that has since gone is listed greyed out, not hidden. */
export function ArtifactList({ artifacts, task, onRemove }: { artifacts: Artifact[]; task?: string; onRemove?: (a: Artifact) => void }) {
  const [reading, setReading] = useState<Artifact | null>(null);
  const [removing, setRemoving] = useState<number | null>(null); // the row whose remove button asks "sure?"
  const { now } = useStore();
  const mobile = isMobile(navigator.userAgent);
  return (
    <div className="@container border-y border-line [&>*+*]:border-t [&>*+*]:border-line" data-testid="artifacts">
      {artifacts.map((a) => {
        const how = openKind(a, mobile);
        const dl = downloadUrl(a);
        const href = a.missing ? undefined : how === "drive" ? a.drive ?? a.url : a.url;
        const sub = task && a.task !== task ? a.task_title ?? a.task : null;
        return (
          <div key={a.id}>
          <div className={cn("group flex min-h-[56px] items-stretch transition-colors hover:bg-[#0f0f12]", a.missing && "opacity-50")} data-testid="artifact" data-open={how}>
            <a href={href} target="_blank" rel="noopener" title={a.path ?? a.url}
              onClick={(e) => { if (how === "read" && !a.missing) { e.preventDefault(); setReading(a); } }}
              className="flex min-w-0 flex-1 items-center gap-3 py-2 pl-4 pr-2 @max-xs:gap-2 @max-xs:pl-1.5">
              {isImage(a) && !a.missing ? (
                <img src={a.url} alt="" loading="lazy" className="size-10 shrink-0 rounded-md border border-line object-cover @max-xs:size-8" />
              ) : isAudio(a) && !a.missing ? (
                <Mic className="size-[18px] shrink-0 text-fg-3" />
              ) : a.kind === "url" ? (
                <ExternalLink className="size-[18px] shrink-0 text-fg-3" />
              ) : (
                <FileText className="size-[18px] shrink-0 text-fg-3" />
              )}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[14.5px] text-fg">{a.label}</span>
                <span className="block truncate font-mono text-[12px] text-fg-3">
                  {a.missing ? "file is gone" : a.kind === "url" ? (a.path ?? a.url.replace(/^https?:\/\//, "")).replace(/^.*\//, "") : a.path?.replace(/^.*\//, "") === a.label ? `${artSize(a.size)}, ${ago(a.time.slice(0, 19), now)}` : `${a.path?.replace(/^.*\//, "")}, ${artSize(a.size)}`}
                </span>
                {sub && <span className="block truncate text-[12px] text-fg-3">from <span className="text-fg-2">{sub}</span></span>}
              </span>
              {how === "read" && viewAs(a) !== "text" ? <Maximize2 className="size-4 shrink-0 text-fg-4 transition-colors group-hover:text-fg-2 @max-xs:hidden" />
                : how === "read" ? <BookOpen className="size-4 shrink-0 text-fg-4 transition-colors group-hover:text-fg-2 @max-xs:hidden" />
                : how === "drive" ? <DriveIcon className="size-4 shrink-0 text-fg-4 transition-colors group-hover:text-fg-2 @max-xs:hidden" />
                : <ArrowUpRight className="size-4 shrink-0 text-fg-4 transition-colors group-hover:text-fg-2 @max-xs:hidden" />}
            </a>
            {dl && (
              <a href={dl} download aria-label={`Download ${a.label}`} title="Download" data-testid="artifact-download"
                className="grid w-12 shrink-0 place-items-center border-l @max-xs:w-9 border-line text-fg-3 transition-colors hover:bg-white/[0.04] hover:text-fg">
                <Download className="size-[18px]" />
              </a>
            )}
            {a.kind === "file" && a.drive && !a.missing && how !== "drive" && (
              <a href={a.drive} target="_blank" rel="noopener" aria-label={`Open ${a.label} in Google Drive`} title="Open in Google Drive" data-testid="artifact-drive"
                className="grid w-12 shrink-0 place-items-center border-l @max-xs:w-9 border-line text-fg-3 transition-colors hover:bg-white/[0.04] hover:text-fg">
                <DriveIcon className="size-[18px]" />
              </a>
            )}
            {onRemove && (
              <button type="button" data-testid="attachment-remove"
                aria-label={removing === a.id ? `Really remove ${a.label}` : `Remove ${a.label}`} title={removing === a.id ? "Tap again to remove" : "Remove"}
                onClick={() => { if (removing === a.id) { setRemoving(null); onRemove(a); } else setRemoving(a.id); }}
                onBlur={() => setRemoving((r) => (r === a.id ? null : r))}
                className={cn("grid shrink-0 place-items-center border-l border-line transition-colors",
                  removing === a.id ? "w-24 bg-well text-[13px] font-medium text-fg" : "w-12 text-fg-4 hover:bg-white/[0.04] hover:text-fg @max-xs:w-9")}>
                {removing === a.id ? "Remove?" : <Trash2 className="size-4" />}
              </button>
            )}
          </div>
          {isAudio(a) && !a.missing && ( // a voice note plays right here
            <audio controls preload="none" src={a.url} className="block h-10 w-full px-3 pb-2" data-testid="attachment-audio" />
          )}
          </div>
        );
      })}
      <ArtifactViewer artifact={reading} onClose={() => setReading(null)} />
    </div>
  );
}
