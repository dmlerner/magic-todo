// Summary first (docs/design-declutter.md P5, MTD-cymbmm; Nielsen's "reminder card" for slow AI work): a finished
// Claude task, and a ticket with comments, lead with one card: what was asked, the first sentence, For you and
// Next, and the files. Everything else (the rest of the result, the notes, the steps, older comments) waits under
// one Details fold. lib/summary.ts splits the text; the brief (docs/design-skimmable-output.md) is its parser.
import { ChevronRight, Copy } from "lucide-react";
import { useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { FindCtx } from "@/components/ItemFind";
import { Markdown } from "@/components/Markdown";
import { DocSheet, OpenFull } from "@/components/MarkdownViewer";
import { useDocBase } from "@/components/docnav";
import { BriefPart, Said } from "@/components/Thread";
import { holds, narrows } from "@/lib/itemfind";
import { isLong } from "@/lib/docs";
import { plainHeadline } from "@/lib/headline";
import { summary, type Link } from "@/lib/summary";

/** The ARTIFACT lines of a text as links (a ticket comment's deliverables; a task has its stored artifacts). */
export function LinkList({ links }: { links: Link[] }) {
  const md = links.map((l) => `- [${(l.label || l.target).replace(/[[\]]/g, "")}](${/\s/.test(l.target) ? `<${l.target}>` : l.target})`).join("\n");
  return <Markdown>{md}</Markdown>;
}

/** The card a finished piece of Claude's work leads with. `asked`: what Alex asked, one line. `files`: the
 *  deliverables (drawn under the parts); `text`'s own ARTIFACT lines when none are given. */
export function SummaryCard({ text, asked, about, files, at, title = "Claude’s result" }: {
  text: string; asked?: string; about?: string; files?: ReactNode; at?: string; title?: string;
}) {
  const s = useMemo(() => summary(text), [text]);
  const gist = s.gist || (s.lead ? "" : plainHeadline(text));
  const [full, setFull] = useState(false);
  const base = useDocBase();
  const deliver = files ?? (s.links.length > 0 && <LinkList links={s.links} />);
  return (
    <div className="rounded-xl border border-line bg-raised p-4 sm:p-5" data-testid="summary-card">
      <div className="float-right -mr-1 -mt-1 ml-2 flex">
        <button type="button" onClick={() => navigator.clipboard?.writeText(text)} aria-label="Copy" title="Copy the whole text"
          className="inline-flex h-8 items-center gap-1 rounded-md px-1.5 text-[13px] text-fg-3 hover:text-fg"><Copy className="size-3.5" /></button>
        {isLong(text) && <OpenFull onClick={() => setFull(true)} />}
      </div>
      {isLong(text) && <DocSheet open={full} onClose={() => setFull(false)} title={title} text={text} base={base} />}
      {asked && <p className="mb-2 truncate text-[13px] text-fg-3" data-testid="summary-asked" title={asked}><span className="font-semibold">You asked</span>  {asked}</p>}
      {gist ? <div data-testid="summary-gist"><Markdown className="text-[16.5px] leading-[1.5] text-fg!">{gist}</Markdown></div>
        : <div data-testid="summary-lead"><Markdown>{s.lead}</Markdown></div>}
      {at && <Said at={at} className="mt-0.5" />}
      <div className="clear-both" />
      {s.top.map((p, i) => <BriefPart key={i} part={p} about={about} />)}
      {deliver && <div className="mt-3" data-testid="summary-files">{deliver}</div>}
    </div>
  );
}

/** The one Details fold under a summary card: closed, its line naming what is inside; it opens by itself when
 *  find inside the item holds a match there or narrows by part:/from:/has:file. `text`: what it holds, for find. */
/** `open`: start (and stay asked to be) open, e.g. the address names a run inside (F12). */
export function DetailsFold({ hint, text, children, open: force }: { hint?: string; text: string; children: ReactNode; open?: boolean }) {
  const find = useContext(FindCtx);
  const auto = !!force || narrows(find) || holds(text, find);
  const [open, setOpen] = useState(auto);
  useEffect(() => { if (auto) setOpen(true); }, [auto]);
  return (
    <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)} className="group" data-testid="details-fold">
      <summary className="flex min-h-10 cursor-pointer list-none items-center gap-1.5 text-[14px] text-fg-2 hover:text-fg pointer-coarse:min-h-11">
        <ChevronRight className="size-4 shrink-0 transition-transform group-open:rotate-90" />
        <span className="shrink-0 font-semibold">Details</span>
        {hint && <span className="min-w-0 truncate text-[13px] text-fg-3" data-testid="details-hint">{hint}</span>}
      </summary>
      {open && <div className="mt-3 grid grid-cols-1 gap-5">{children}</div>}
    </details>
  );
}

/** "Changed, Real run, 41 steps": the first few things a Details fold holds. */
export function detailsHint(bits: (string | false | null | undefined)[], max = 4): string {
  const got = bits.filter((b): b is string => !!b);
  return got.length > max ? `${got.slice(0, max).join(", ")}, …` : got.join(", ");
}
