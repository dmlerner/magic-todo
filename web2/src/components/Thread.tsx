// The conversation with Claude, one transcript for every item that has one (docs/design-ground-up-ui.md 4.4,
// item 3; UI 9): a chat and a Claude task draw the same thing. Alex's words as bubbles; Claude's words as
// text; each stretch of Claude's work between them folded into one line (open while it runs, showing the
// current step); Claude's question as the Needs you message and its result as the result message; failures
// and stops; the status line last. Before the steps have loaded it is drawn from the cache: the task's
// notes (what was asked, and every "[date Claude]" / "[date Alex]" entry the dispatcher and replies put
// there), the run's question and the task's result.
import { ChevronDown, ChevronRight, Copy, MessageSquare, ShieldCheck, Sparkle } from "lucide-react";
import { createContext, Fragment, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { doing, pickThought, turnChain, type Shown } from "@/data/thoughts";
import type { Artifact, Run, RunReply, Step, Task } from "@/data/types";
import { ActivityFeed, ArtifactList, ReviewBody, toolLine, toolName, visibleSteps } from "@/components/Activity";
import { reviewLook, reviewOf } from "@/lib/review";
import { chatItems, jobItems, noteEntries, runStarts, sameText, skimRows, type Item, type Row } from "@/data/transcript";
import { ClaudeMark } from "@/components/badges";
import { FindCtx } from "@/components/ItemFind";
import { Markdown } from "@/components/Markdown";
import { DocSheet, OpenFull } from "@/components/MarkdownViewer";
import { useDocBase } from "@/components/docnav";
import { isLong } from "@/lib/docs";
import { useStore } from "@/data/store";
import { brief, type Kind, type Part } from "@/lib/brief";
import { summary } from "@/lib/summary";
import { holds, keeps, narrows } from "@/lib/itemfind";
import { said as saidAt, saidFull } from "@/lib/dates";
import { plainHeadline } from "@/lib/headline";
import { chatHere } from "@/components/ChatAbout";
import { RUN_PARAM } from "@/lib/pane";
import { useUI } from "@/ui-state";
import { cn } from "@/lib/utils";

// the items are built in data/transcript.ts (pure, unit-tested); re-exported for the screens that draw a thread
export { chatItems, jobItems, noteEntries, sameText, type Item };

const REPLY_STATE: Record<RunReply["status"], string> = { queued: "Queued: Claude picks it up in a moment", running: "Claude is on it", done: "", failed: "Not sent: send it again", stopped: "Stopped by you" };

export function Bubble({ children, files, task, status, quote }: { children: string; files?: Artifact[]; task?: string; status?: ReactNode; quote?: string }) {
  return (
    <div className="grid justify-items-end gap-1.5" data-testid="chat-alex">
      {files && files.length > 0 && <div className="w-full max-w-[85%] sm:max-w-[420px]" data-testid="chat-files"><ArtifactList artifacts={files} task={task} /></div>}
      <div className="max-w-[85%] break-words rounded-2xl rounded-br-md bg-well px-4 py-2.5 [overflow-wrap:anywhere]">
        {quote && <blockquote className="mb-1.5 line-clamp-4 whitespace-pre-wrap border-l-[3px] border-line-strong pl-3 text-[13.5px] leading-[19px] text-fg-3" data-testid="chat-alex-quote">{quote}</blockquote>}
        <Markdown breaks className="text-[15px] leading-[22px] text-fg">{children}</Markdown></div>
      {status}
    </div>
  );
}

/** "Show all" (todo cyfk): every fold of the conversation open at once; per view of the page, not remembered. */
const ShowAll = createContext(false);

/** A fold that follows "Show all" and can still be toggled by hand. */
function useFold(text?: string): [boolean, (v: boolean) => void] {
  const all = useContext(ShowAll);
  const has = holds(text ?? "", useContext(FindCtx)); // find inside the item opens every fold holding a match (UI 13b)
  const [open, setOpen] = useState(all || has);
  useEffect(() => setOpen(all || has), [all, has]);
  return [open, setOpen];
}

/** "Chat about this part": the task's inline chat with the part quoted (docs/design-skimmable-output.md 2.3, design-panes
 *  F10); the new-chat screen when the task's page isn't on screen to take it. */
function ChatPart({ about, title, text }: { about: string; title: string; text: string }) {
  return (
    <button type="button" aria-label="Chat about this part" title="Chat about this part" data-testid="part-chat"
      onClick={(e) => { e.preventDefault(); e.stopPropagation(); chatHere({ about, quote: `${title}\n${text}` }); }}
      className="-my-1 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-fg-4 hover:text-fg pointer-coarse:size-10">
      <MessageSquare className="size-3.5" />
    </button>
  );
}

/** The `changed` part: its first CHANGED_LINES lines, then "N more". */
const CHANGED_LINES = 3;
function ChangedBody({ text }: { text: string }) {
  const all = useContext(ShowAll);
  const lines = text.split("\n").filter((l) => l.trim());
  const has = holds(lines.slice(CHANGED_LINES).join("\n"), useContext(FindCtx));
  const [open, setOpen] = useState(all || has);
  useEffect(() => { if (all || has) setOpen(true); }, [all, has]);
  if (open || lines.length <= CHANGED_LINES) return <Markdown>{text}</Markdown>;
  return (
    <>
      <Markdown>{lines.slice(0, CHANGED_LINES).join("\n")}</Markdown>
      <button type="button" onClick={() => setOpen(true)} data-testid="brief-more-lines" className="mt-1 min-h-8 text-[13.5px] text-fg-3 hover:text-fg">{lines.length - CHANGED_LINES} more</button>
    </>
  );
}

export function BriefPart({ part, about, flat }: { part: Part; about?: string; flat?: boolean }) {
  const [open, setOpen] = useFold(`${part.title}\n${part.text}`);
  const chat = about ? <ChatPart about={about} title={part.title} text={part.text} /> : null;
  if (part.kind === "more" && !flat) return (
    <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)} className="group border-t border-line first:border-t-0" data-testid="brief-part" data-kind="more">
      <summary className="flex min-h-10 cursor-pointer list-none items-center gap-1.5 text-[13.5px] text-fg-3 hover:text-fg">
        <ChevronRight className="size-3.5 shrink-0 transition-transform group-open:rotate-90" />
        <span className="min-w-0 flex-1 truncate" data-testid="brief-title">{part.title}</span>{chat}
      </summary>
      <div className="mb-2 mt-1"><Markdown>{part.text}</Markdown></div>
    </details>
  );
  const you = part.kind === "you";
  return (
    <div className={cn("mt-3", you && "border-l-[3px] border-line-strong pl-3")} data-testid="brief-part" data-kind={part.kind}>
      <div className="flex items-center gap-1">
        <span className={cn("min-w-0 flex-1 truncate text-[12px] font-semibold", you ? "text-fg" : "text-fg-3")} data-testid="brief-title">{part.title}</span>{chat}
      </div>
      {part.kind === "changed" && !flat ? <ChangedBody text={part.text} /> : <Markdown>{part.text}</Markdown>}
    </div>
  );
}

/** Claude's text as its brief (docs/design-skimmable-output.md): the gist; what Alex must do, accented; what
 *  happens next; what changed (3 lines); then every other part folded to its heading. `about`: the task, which
 *  puts a Chat button on each part's heading. */
export function ResultCard({ text, copy, about, only }: { text: string; copy?: boolean; about?: string; only?: Kind[] }) {
  const b = useMemo(() => brief(text), [text]);
  const gist = only ? "" : b.gist; // `only` (a part: term in the find line): just those parts, no gist
  // a result that opens with a table, list or code has no gist: that opening is shown, not folded as "Details"
  const lead = !only && !gist && b.parts[0]?.title === "Details" && b.parts[0].kind === "more" ? b.parts[0] : null;
  const all = only ? b.parts.filter((p) => only.includes(p.kind)) : b.parts;
  const parts = lead ? all.slice(1) : all;
  const [full, setFull] = useState(false);
  const base = useDocBase();
  const copyBtn = copy && (
    <button type="button" onClick={() => navigator.clipboard?.writeText(text)} className="float-right -mr-1 -mt-1 ml-2 inline-flex h-8 items-center gap-1 rounded-md px-1.5 text-[13px] text-fg-3 hover:text-fg"><Copy className="size-3.5" />Copy</button>
  );
  // the whole result in the one viewer (MTD-aztc61): every part unfolded, an outline, Raw
  const fullBtn = !only && isLong(text) && <OpenFull onClick={() => setFull(true)} className="float-right -mr-1 -mt-1 ml-1" />;
  return (
    <div className="rounded-xl border border-line bg-raised p-4 sm:p-5" data-testid="result">
      {copyBtn}{fullBtn}
      {fullBtn && <DocSheet open={full} onClose={() => setFull(false)} title="Claude’s result" text={text} base={base} />}
      {gist ? <div data-testid="result-headline"><Markdown className="text-[16.5px] leading-[1.5] text-fg!">{gist}</Markdown></div>
        : lead ? <Markdown>{lead.text}</Markdown> : !parts.length && !only ? <Markdown>{text}</Markdown> : null}
      {parts.some((p) => p.kind !== "more") && <div className="clear-both" />}
      {parts.filter((p) => p.kind !== "more").map((p, i) => <BriefPart key={`o${i}`} part={p} about={about} />)}
      {parts.some((p) => p.kind === "more") && (
        <div className="mt-3 border-t border-line pt-1" data-testid="brief-folds">
          {parts.filter((p) => p.kind === "more").map((p, i) => <BriefPart key={`m${i}`} part={p} about={about} />)}
        </div>
      )}
    </div>
  );
}

/** What a summary card (components/Summary.tsx) leaves out of a result: what changed and every other part, each
 *  open under its heading (the Details fold they sit in is the one level, MTD-cymbmm). Nothing when it is all
 *  in the card. A result that opens with a table, list or code has no gist: that opening is its first part. */
export function RestOfResult({ text, about }: { text: string; about?: string }) {
  const rest = useMemo(() => summary(text).rest, [text]);
  if (!rest.length) return null;
  return (
    <div className="rounded-xl border border-line bg-raised px-4 pb-4 pt-1 sm:px-5" data-testid="result-rest">
      {rest.map((p, i) => <BriefPart key={i} part={p} about={about} flat />)}
    </div>
  );
}

/** The coordinator's review of the run, between Claude's words: a small line of its own (MTD-hw6kd1). */
function ReviewLine({ step }: { step: Step }) {
  const look = reviewLook(reviewOf(step)!);
  return (
    <div className="flex min-w-0 items-start gap-2 text-[13px]" data-testid="chat-review">
      <ShieldCheck className={cn("mt-[3px] size-3.5 shrink-0", look.tone === "today" ? "text-today" : look.tone === "claude" ? "text-claude" : "text-fg-4")} />
      <div className="min-w-0 flex-1">
        <span className="text-[12px] font-medium text-fg-3">{look.label}</span>
        <ReviewBody look={look} />
      </div>
    </div>
  );
}

/** Claude's commentary and work between two things that matter (todo tr0s: "very few updates … as long as I can
 *  drill in"): one quiet line, "37 steps, 9 updates", that opens into them as they were (each update, each work fold). */
function Stretch({ items, children }: { items: Item[]; children: ReactNode }) {
  const said = items.filter((i): i is Extract<Item, { kind: "claude" }> => i.kind === "claude");
  const steps = items.flatMap((i) => (i.kind === "tools" ? visibleSteps(i.steps) : []));
  const tools = steps.filter((s) => s.kind === "tool").length;
  const text = [...said.map((i) => i.text), ...steps.map((s) => `${s.summary} ${s.data.text ?? ""} ${s.kind === "tool" ? toolLine(s) : ""}`)].join("\n");
  const [open, setOpen] = useFold(text);
  const parts = [tools ? `${tools} ${tools === 1 ? "step" : "steps"}` : "", said.length ? `${said.length} ${said.length === 1 ? "update" : "updates"}` : ""].filter(Boolean);
  return (
    <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)} className="group/stretch -my-2" data-testid="stretch">
      <summary className="flex min-h-9 cursor-pointer list-none items-center gap-2 text-[13px] text-fg-3 hover:text-fg pointer-coarse:min-h-10">
        <ChevronRight className="size-3.5 shrink-0 transition-transform group-open/stretch:rotate-90" />
        <span className="shrink-0 tnum">Worked: {parts.join(", ") || "thought it through"}</span>
        <Said at={said[said.length - 1]?.at} inline className="ml-auto shrink-0 text-fg-4" />
      </summary>
      <div className="ml-[7px] mt-2 grid gap-5 border-l border-line pb-1 pl-5">{children}</div>
    </details>
  );
}

/** A stretch of Claude's work between two things said, folded into one line; it opens into the steps. */
function WorkFold({ steps, replies }: { steps: Step[]; replies?: RunReply[] }) {
  const shown = visibleSteps(steps);
  const [open, setOpen] = useFold(shown.map((s) => `${s.summary} ${s.data.text ?? ""} ${s.kind === "tool" ? toolLine(s) : ""}`).join("\n"));
  const tools = shown.filter((s) => s.kind === "tool");
  if (!shown.length) return null;
  const last = [...tools].reverse()[0] ?? shown[shown.length - 1];
  const failed = tools.some((s) => s.data.ok === false);
  return (
    <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)} className="group -my-2" data-testid="work">
      <summary className="flex min-h-9 cursor-pointer list-none items-center gap-2 text-[13px] text-fg-3 hover:text-fg pointer-coarse:min-h-10">
        <ChevronRight className="size-3.5 shrink-0 transition-transform group-open:rotate-90" />
        <span className="shrink-0 tnum">{tools.length ? `${tools.length} ${tools.length === 1 ? "step" : "steps"}` : "Thought it through"}</span>
        <span className="min-w-0 truncate text-fg-4">{doing(last)}</span>
        {failed && <span className="shrink-0 text-fg-3">a step failed</span>}
      </summary>
      <div className="mt-3 rounded-xl border border-line bg-raised px-4 pb-0 pt-4"><ActivityFeed steps={shown} replies={replies} tail={12} /></div>
    </details>
  );
}

/** The attachments a message names, from the activity's artifact list (those not there yet are left out). */
export const filesOf = (ids: number[] | undefined, all: Artifact[] | undefined) =>
  ids?.length ? ids.map((i) => all?.find((x) => x.id === i)).filter((x): x is Artifact => !!x) : undefined;


/** The id of the step the working line shows: the newest, changing at most every THOUGHT_MIN_MS. */
function useSteadyThought(newest: number | null): number | null {
  const [shown, setShown] = useState<Shown>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const r = pickThought(shown, newest, Date.now());
    if (r.shown !== shown) setShown(r.shown);
    if (r.recheckIn == null) return;
    const h = setTimeout(() => setTick((n) => n + 1), r.recheckIn);
    return () => clearTimeout(h);
  }, [newest, shown, tick]);
  return shown ? shown.id : newest;
}

/** A thought, or what a tool call is for in words ("Reading rei.com", "Running the sweep", todo j37p); the raw
 *  call is in its tooltip and on the Activity timeline. */
const ChainLine = ({ s }: { s: Step }) => s.kind === "thinking"
  ? <span className="italic">{s.summary}</span>
  : <span title={`${toolName(s)}: ${toolLine(s)}`}>{doing(s)}</span>;

/** While a turn runs: Claude's latest thought or tool call (todo ergx), so Alex can tell it isn't stuck;
 *  it changes at most every 12 s, and taps open into the turn's whole chain of thought. */
function Working({ steps, starting }: { steps: Step[]; starting: boolean }) {
  const chain = useMemo(() => turnChain(steps), [steps]);
  const id = useSteadyThought(chain.length ? chain[chain.length - 1].id : null);
  const shown = chain.find((s) => s.id === id);
  const [open, setOpen] = useState(false);
  return (
    <div className="grid gap-2">
      <button type="button" disabled={!chain.length} onClick={() => setOpen((o) => !o)} aria-expanded={open}
        className="group flex min-w-0 items-center gap-3 text-left text-[13px] text-fg-3 disabled:cursor-default" role="status" data-testid="chat-typing">
        <ClaudeMark running size={14} />
        <span className="flex shrink-0 gap-1" aria-hidden>{[0, 1, 2].map((i) => <span key={i} className="size-1.5 rounded-full bg-claude animate-pulse-dot" style={{ animationDelay: `${i * 200}ms` }} />)}</span>
        <span key={shown?.id ?? "none"} className="min-w-0 truncate animate-fade-up" data-testid="chat-thought">
          {shown ? <ChainLine s={shown} /> : starting ? "Starting…" : "Claude is working…"}
        </span>
        {chain.length > 0 && <ChevronDown className={cn("size-3.5 shrink-0 text-fg-4 transition-transform group-hover:text-fg-2", open && "rotate-180")} />}
      </button>
      {open && (
        <ol className="ml-[7px] grid gap-2.5 border-l border-line py-1 pl-5 text-[13.5px] leading-[20px] text-fg-2 animate-fade-up" data-testid="chat-chain">
          {chain.map((s) => (
            <li key={s.id} className="min-w-0 break-words [overflow-wrap:anywhere]">
              {s.kind === "thinking"
                ? <Markdown className="text-[13.5px] leading-[20px] text-fg-2">{s.data.text ?? s.summary}</Markdown>
                : <span className={"text-fg-3"}><ChainLine s={s} /></span>}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}


/** The conversation itself: items, a failure the steps don't show, the live work line and the status line.
 *  No scroller and no reply box: the page pins those around it. `waiting`: a chat's messages still on this
 *  device (store.chatOutbox, todo xs4j), shown as sent and marked waiting ("Sending…" while online, todo mbag). */
export function Thread({ task, items, artifacts, run, steps, waiting, replies, status, summarized }: {
  task: Task; items: Item[]; artifacts?: Artifact[]; run?: Run; steps: Step[]; replies?: RunReply[]; status?: ReactNode;
  /** the result leads the page as its summary card (components/Summary.tsx): here only the rest of it */
  summarized?: boolean;
  waiting?: { first: boolean; messages: { op: string; text: string }[]; sending?: boolean; stalled?: boolean; failed?: string };
}) {
  const working = !!run && (run.status === "running" || (run.status === "queued" && !run.retrying));
  const failure = run && (run.status === "failed" || run.retrying) && run.run?.error;
  const lastClaude = items.findLastIndex((i) => i.kind === "claude");
  // while Claude works, the stretch it is in is the live line below, not a fold
  const liveTools = working && items[items.length - 1]?.kind === "tools" ? items.length - 1 : -1;
  const replyOf = (id?: string) => (id == null ? undefined : replies?.find((r) => r.id === id));
  const [showAll, setShowAll] = useState(false);
  const find = useContext(FindCtx);
  const narrow = narrows(find); // part: / from: / has:file in the item's find line: only those messages and parts
  const kept = (it: Item) => !narrow || keeps(find, it.kind === "alex" || it.kind === "claude" ? it.kind : "other", "text" in it ? it.text : "", it.kind === "alex" ? it.files?.length ?? 0 : 0);
  const starts = useMemo(() => runStarts(items), [items]);
  useScrollToRun(starts);
  // A chat is the conversation itself: every message of Claude's is drawn in full, as the newest is; only the
  // work between them folds (todo f48k: older messages folding to a gist is for a job's transcript).
  const chat = !!task.chat;
  // A message drawn in full in this view (the newest, until another comes) stays open when a newer one arrives,
  // so what Alex is reading doesn't snap shut under him (todo f48k). Per view of the page, not remembered; only
  // once the steps are in (the cache's draw before them can end on an older message than the run's newest).
  const seen = useRef(new Set<string>());
  if (lastClaude >= 0 && steps.length) seen.current.add((items[lastClaude] as Extract<Item, { kind: "claude" }>).text);
  const foldable = items.some((i, n) => i.kind === "tools" || (i.kind === "claude" && ((n !== lastClaude && !chat) || brief(i.text).parts.length > 0)));
  const draw = (n: number) => { const it = items[n]; return <Fragment key={it.key}>{starts.has(n) && <span hidden data-run-start={starts.get(n)} />}{!kept(it) ? null : it.kind === "alex" ? (() => {
          const r = replyOf(it.reply);
          const st = r && REPLY_STATE[r.status] ? (r.status === "queued" && run?.status === "running" ? "Queued: Claude reads it when this turn ends" : REPLY_STATE[r.status]) : "";
          return <Bubble key={it.key} files={filesOf(it.files, artifacts)} task={task.id} quote={it.quote}
            status={st ? <p className={cn("text-[12px]", r!.status === "failed" ? "text-fg-2" : "text-fg-3")} data-testid="reply-state">{st}</p> : undefined}>{it.text}</Bubble>;
        })()
        : it.kind === "claude" ? (find?.parts.length ? <div key={it.key} className="min-w-0"><ResultCard text={it.text} about={task.id} only={find.parts} /><Said at={it.at} className="mt-0.5" /></div>
          : <ClaudeSays key={it.key} item={it} last={n === lastClaude} full={chat} about={task.id} summarized={summarized} wasOpen={seen.current.has(it.text)} />)
        : it.kind === "tools" ? (n === liveTools ? null : <WorkFold key={it.key} steps={it.steps} replies={replies} />)
        : it.kind === "note" ? <p key={it.key} className="text-center text-[12.5px] text-fg-3" data-testid="chat-note">{it.text}</p>
        : it.kind === "review" ? <ReviewLine key={it.key} step={it.step} />
        : <div key={it.key} role={it.stopped ? undefined : "alert"} data-testid={it.stopped ? "chat-stopped" : "chat-error"}
            className={cn("rounded-xl px-4 py-3 text-[14px]", it.stopped ? "text-fg-3" : "border border-line bg-well text-fg-2")}>{it.stopped ? "Stopped by you." : it.text}</div>}</Fragment>; };
  // a job's commentary and work fold into one line per stretch (data/transcript.ts skimRows); a chat is its messages
  const rows: Row[] = chat || narrow ? items.map((_, n) => ({ kind: "item", n })) : skimRows(items, liveTools);
  return (
    <ShowAll.Provider value={showAll}>
      {foldable && (
        <div className="-mb-2 flex min-w-0 justify-end">
          <button type="button" onClick={() => setShowAll((v) => !v)} aria-pressed={showAll} data-testid="show-all"
            className="inline-flex min-h-8 items-center rounded-md px-1.5 text-[13px] text-fg-3 hover:text-fg pointer-coarse:min-h-10">{showAll ? "Fold all" : "Show all"}</button>
        </div>
      )}
      {narrow && !items.some(kept) && <p className="text-[14px] text-fg-3" data-testid="find-none">Nothing in this conversation matches.</p>}
      {rows.map((r) => r.kind === "item" ? draw(r.n)
        : <Stretch key={items[r.ns[0]].key} items={r.ns.map((n) => items[n])}>{r.ns.map(draw)}</Stretch>)}
      {failure && !items.some((i) => i.kind === "error") && (
        <div className="rounded-xl border border-line bg-well px-4 py-3 text-[14px] text-fg-2" role="alert" data-testid="chat-error">
          {run.attempt > 1 || run.retrying ? <div className="font-medium text-fg">Attempt {run.attempt} failed{run.retrying ? ", trying again" : ""}</div> : null}
          <div className="break-words font-mono text-[12.5px] text-fg-2">{failure}</div>
        </div>
      )}
      {!narrow && waiting?.messages.map((m) => <Bubble key={m.op}>{m.text}</Bubble>)}
      {(waiting?.first || !!waiting?.messages.length) && <p className="-mt-3 text-right text-[12.5px] text-fg-3" data-testid="chat-waiting" data-sending={waiting?.sending ? "" : undefined}>{waiting?.failed ? `Server rejected this: ${waiting.failed}. It is still on this device (Retry in the bar above).` : waiting?.stalled ? "Not saved to the server yet. Still on this device, retrying." : waiting?.sending ? "Sending…" : "Waiting to send: it goes when you're back online."}</p>}
      {working && <div data-testid="now"><Working steps={steps} starting={run?.status === "queued"} /></div>}
      {status}
    </ShowAll.Provider>
  );
}

/** `#/i/run/<key>` (F12): the address names a run (`?run=<key>`, lib/pane.ts homeOf); once the run's first item is
 *  drawn, scroll it to the top, once per key. After the page's own opening scroll (Frame's useOpenAt, which runs in the
 *  parent's effect, after this one), so it waits two frames. */
function useScrollToRun(starts: Map<number, string>) {
  const want = useUI().route.params.get(RUN_PARAM);
  const here = !!want && [...starts.values()].includes(want);
  const done = useRef<string | null>(null);
  useEffect(() => {
    if (!want || !here || done.current === want) return;
    done.current = want;
    const raf = requestAnimationFrame(() => requestAnimationFrame(() => {
      const mark = document.querySelector(`[data-run-start="${CSS.escape(want)}"]`);
      const at = mark?.nextElementSibling as HTMLElement | null | undefined;
      at?.scrollIntoView({ block: "start" });
      at?.setAttribute("data-run-target", "");
    }));
    return () => cancelAnimationFrame(raf);
  }, [want, here]);
}

/** When Claude said it (todo v62d): "2:14 PM · 3 h ago" under the message, so a stale answer shows. Hover shows
 *  the full date and time; a tap swaps to it (phones have no hover). `inline`: inside another button (a folded
 *  line), so a plain span with the tooltip only. */
export function Said({ at, inline, className }: { at?: string; inline?: boolean; className?: string }) {
  const { now } = useStore();
  const [full, setFull] = useState(false);
  if (!at) return null;
  const short = saidAt(at, now), long = saidFull(at);
  const cls = cn("tnum text-[12px] text-fg-3", className);
  if (inline) return <time dateTime={at} title={long} className={cls} data-testid="said-at">{short}</time>;
  return (
    <button type="button" onClick={() => setFull((v) => !v)} title={long} data-testid="said-at"
      className={cn("inline-flex min-h-6 items-center hover:text-fg-2", cls)}><time dateTime={at}>{full ? long : short}</time></button>
  );
}

/** An older message of Claude's: its gist as one line, "more" opens its brief. Also an older ticket comment and a
 *  History change's long text (UI 17b: the brief rule, docs/design-skimmable-output.md 2.2). */
export function OlderSays({ text, about, at }: { text: string; about?: string; at?: string }) {
  const { gist, parts } = useMemo(() => brief(text), [text]);
  const [open, setOpen] = useFold(text);
  const line = gist || plainHeadline(text);
  const more = parts.length > 0 || !gist;
  if (!more) return <div className="min-w-0 scroll-mt-3" data-testid="chat-claude"><Markdown className="text-[15.5px] leading-[24px] text-fg">{text}</Markdown><Said at={at} /></div>;
  return (
    <div className="min-w-0 scroll-mt-3" data-testid="chat-claude" data-folded={open ? "false" : "true"}>
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} data-testid="older-toggle"
        className="group flex min-h-9 w-full min-w-0 items-center gap-1.5 text-left text-[15px] text-fg-2 hover:text-fg pointer-coarse:min-h-10">
        <ChevronRight className={cn("size-3.5 shrink-0 text-fg-3 transition-transform", open && "rotate-90")} />
        <span className="min-w-0 flex-1 truncate" data-testid="older-gist">{line}</span>
        <Said at={at} inline className="shrink-0" />
        <span className="shrink-0 text-[13px] text-fg-3">{open ? "less" : "more"}</span>
      </button>
      {open && <div className="mt-1"><ResultCard text={text} about={about} /></div>}
    </div>
  );
}

/** What Claude said: its words, its question (Needs you), or its result. The last one is where the page opens.
 *  An older one folds to its gist, unless `full` (a chat: the words are the conversation) or `wasOpen` (it was
 *  drawn in full in this view, so it stays as Alex was reading it, todo f48k). */
function ClaudeSays({ item, last, full, wasOpen, about, summarized }: { item: Extract<Item, { kind: "claude" }>; last: boolean; full?: boolean; wasOpen?: boolean; about: string; summarized?: boolean }) {
  const mark = last ? { "data-last-claude": "" } : {};
  if (item.role === "result" && last && summarized) return <div {...mark} className="min-w-0 scroll-mt-3"><RestOfResult text={item.text} about={about} /><Said at={item.at} className="mt-0.5" /></div>;
  if (item.role === "needs") return (
    <div {...mark} className="scroll-mt-3 rounded-2xl border border-line bg-well p-4" data-testid="needs-you">
      <div className="mb-1.5 flex items-center gap-2 text-[12.5px] font-semibold text-fg"><Sparkle className="size-3.5 text-today" fill="currentColor" />Needs you
        <Said at={item.at} className="ml-auto font-normal normal-case tracking-normal" /></div>
      <Markdown className="text-[15.5px] text-fg">{item.text}</Markdown>
    </div>
  );
  if (item.role === "result") return <div {...mark} className="min-w-0 scroll-mt-3"><ResultCard text={item.text} copy about={about} /><Said at={item.at} className="mt-0.5" /></div>;
  if (!last && !full && !wasOpen) return <OlderSays text={item.text} about={about} at={item.at} />;
  return <div {...mark} className="min-w-0 scroll-mt-3" data-testid="chat-claude"><Markdown className="text-[15.5px] leading-[24px] text-fg">{item.text}</Markdown><Said at={item.at} /></div>;
}
