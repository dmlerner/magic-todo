import { Bot, ChevronRight, ChevronsDown, Download, Keyboard as KeyboardIcon, FolderGit2, KeyRound, Minus, Plus, RefreshCw, Server, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { usePebble } from "@/data/pebble";
import { useStore } from "@/data/store";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { Switch } from "@/components/ui/switch";
import { PROJECT_PARAM, projectNav } from "@/components/Pebble";
import { KEY_SUMMARY } from "@/keymap";
import { useAdvance, useKeyHints, usePadding, useWidth } from "@/lib/prefs";
import { PADDINGS, WIDTHS } from "@/lib/spacing";
import { href } from "@/lib/router";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { ScreenHeader } from "./ScreenHeader";
import { UsageReportBody } from "@/components/UsageReport";
import { OfflineLogBody } from "@/components/OfflineLog";

function Card({ title, sub, children }: { title: string; sub?: string; children: ReactNode }) {
  return (
    <section>
      <div className="px-1 pb-2.5">
        <h2 className="text-[13px] font-semibold text-fg-2">{title}</h2>
        {sub && <p className="mt-0.5 text-[13px] text-fg-3">{sub}</p>}
      </div>
      <div className="border-y border-line [&>*+*]:border-t [&>*+*]:border-line">{children}</div>
    </section>
  );
}

function Row({ label, hint, children, icon }: { label: string; hint?: ReactNode; children?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="flex min-h-[60px] items-center gap-3 px-4 py-3">
      {icon && <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-well text-fg-2 [&_svg]:size-[18px]">{icon}</span>}
      <div className="min-w-0 flex-1">
        <div className="text-[15px] text-fg">{label}</div>
        {hint && <div className="mt-0.5 text-[13px] leading-[18px] text-fg-3">{hint}</div>}
      </div>
      {children}
    </div>
  );
}

function Stepper({ value, set, min, max, suffix, disabled }: { value: number; set: (n: number) => void; min: number; max: number; suffix?: string; disabled?: boolean }) {
  return (
    <div className="flex items-center rounded-lg bg-well shadow-[inset_0_0_0_1px_var(--color-line-strong)]">
      <button type="button" aria-label="Less" disabled={disabled || value <= min} onClick={() => set(value - 1)} className="grid size-10 place-items-center text-fg-2 hover:text-fg disabled:text-fg-4 pointer-coarse:size-11"><Minus className="size-4" /></button>
      <span className="min-w-[44px] text-center text-[15px] font-semibold text-fg tnum">{value}{suffix}</span>
      <button type="button" aria-label="More" disabled={disabled || value >= max} onClick={() => set(value + 1)} className="grid size-10 place-items-center text-fg-2 hover:text-fg disabled:text-fg-4 pointer-coarse:size-11"><Plus className="size-4" /></button>
    </div>
  );
}

function Segmented<T extends string>({ value, set, options }: { value: T; set: (v: T) => void; options: { v: T; label: string }[] }) {
  return (
    <div className="grid auto-cols-fr grid-flow-col rounded-lg bg-well p-1 shadow-[inset_0_0_0_1px_var(--color-line-strong)]">
      {options.map((o) => (
        <button key={o.v} type="button" aria-pressed={value === o.v} onClick={() => set(o.v)}
          className={cn("h-8 rounded-md px-3 text-[13.5px] font-medium transition-colors pointer-coarse:h-10", value === o.v ? "bg-fg text-black" : "text-fg-2 hover:text-fg")}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Status({ ok, children }: { ok: boolean; children: ReactNode }) {
  return <span className={cn("inline-flex items-center gap-1.5 text-[13px]", "text-fg-2")}><span className={cn("size-1.5 rounded-full", ok ? "bg-accent" : "bg-late")} />{children}</span>;
}

/** The browser's install prompt, kept for the Install button (Chrome fires it once per load). */
type InstallEvent = Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: string }> };
let installEvent: InstallEvent | null = null;
window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installEvent = e as InstallEvent; });

function KeyHintsRow() {
  const [on, setOn] = useKeyHints();
  return (
    <Row icon={<KeyboardIcon />} label="Keyboard hints" hint="Key chips on buttons and the Find box, and the shortcuts in the empty detail pane. Ctrl K and ? work either way.">
      <Switch checked={on} onCheckedChange={setOn} aria-label="Show keyboard hints" />
    </Row>
  );
}

/** Advance (docs/design-ground-up-ui.md 4.4, item 7): what the detail does when Done, Snooze, Archive, a reply
 *  to Needs you or an answer takes the open item out of its section. A device pref. */
function AdvanceRow() {
  const [pref, setPref] = useAdvance();
  return (
    <Row icon={<ChevronsDown />} label="Open the next item" hint={pref === "next" ? "After Done, Archive or a reply, the next item of the section opens" : "After Done, Archive or a reply, back to the list"}>
      <Switch checked={pref === "next"} onCheckedChange={(on) => setPref(on ? "next" : "list")} aria-label="Open the next item after Done, Archive or a reply" />
    </Row>
  );
}

/** Width and Padding (todo 696d, lib/spacing.ts): how wide lists and items grow, and their side margins. Per device. */
function SpacingRows({ phone }: { phone: boolean }) {
  const [width, setWidth] = useWidth();
  const [padding, setPadding] = usePadding();
  const row = (label: string, hint: string, seg: ReactNode, testid: string) => (
    <div className="grid grid-cols-1 gap-2.5 px-4 py-3.5" data-testid={testid}>
      <div>
        <div className="text-[15px] text-fg">{label}</div>
        <div className="mt-0.5 text-[13px] text-fg-3">{hint}</div>
      </div>
      {seg}
    </div>
  );
  return <>
    {!phone && row("Width", width === "narrow" ? "Lists and items as narrow as they used to be" : width === "full" ? "Lists and items use the whole window" : "How wide lists and items grow on a big window",
      <Segmented value={width} set={setWidth} options={WIDTHS} />, "setting-width")}
    {row("Padding", "The space at the left and right of lists and items", <Segmented value={padding} set={setPadding} options={PADDINGS} />, "setting-padding")}
  </>;
}

function InstallRow() {
  const [ev, setEv] = useState(installEvent);
  useEffect(() => {
    const on = (e: Event) => setEv(e as InstallEvent);
    window.addEventListener("beforeinstallprompt", on);
    return () => window.removeEventListener("beforeinstallprompt", on);
  }, []);
  const standalone = matchMedia("(display-mode: standalone)").matches;
  const hint = standalone ? "Running as the installed app" : ev ? "Opens full screen from its own icon; works offline, read-only" : location.protocol === "https:" ? "Chrome menu ⋮ → Add to Home screen" : "Install from the https:// tailnet address (docs/install.md)";
  return (
    <Row icon={<Download />} label={standalone ? "Installed" : "Install the app"} hint={hint}>
      {ev && !standalone && <Button variant="secondary" size="sm" onClick={async () => { await ev.prompt(); setEv(null); installEvent = null; }}>Install</Button>}
    </Row>
  );
}

/** Pebble projects (MTD-sdk845): every folder under life/ with a .pebble/, found by a scan that
 *  keeps running, plus folders added here; a switch hides one from the Claude tab. */
function PebbleCard() {
  const { view, saveSettings, refresh } = usePebble();
  const { online } = useStore();
  const readOnly = !online; // settings are the server's
  const [path, setPath] = useState("");
  if (!view) return null;
  const s = view.settings;
  const at = view.scanned_at ? new Date(view.scanned_at) : null;
  const busy = view.loading || view.refreshing;
  const setHidden = (p: string, hide: boolean) => void saveSettings({ hidden: hide ? [...s.hidden, p] : s.hidden.filter((x) => x !== p) });
  const add = async () => {
    const v = path.trim();
    if (v && (await saveSettings({ extra: [...s.extra, v] }))) setPath("");
  };
  const shown = view.projects.filter((p) => !p.hidden).length;
  return (
    <Card title="Pebble projects" sub={`Their open tickets show on the Claude tab; Ask Alex ones wait for you there. Found by scanning ${view.root.split("/").pop()}/ and kept up to date.`}>
      <div data-testid="pebble-settings">
        {view.projects.map((p) => {
          const c = p.counts;
          const hint = p.hidden ? "Hidden" : p.error ? p.error : !p.loaded ? "Reading…"
            : [c.asks && `${c.asks} asking you`, c.in_progress && `${c.in_progress} in progress`, c.open && `${c.open} open`].filter(Boolean).join(", ") || "Nothing open";
          return (
            <div key={p.path} className={cn("flex min-h-[56px] items-center gap-3 border-t border-line pr-4 first:border-t-0", p.hidden && "opacity-60")} data-project={p.key}>
              {/* the project itself: opens its page (screens/Project.tsx) */}
              <a href={href("claude", null, { [PROJECT_PARAM]: p.key })} onClick={() => { projectNav.fromApp = true; }} aria-label={`Open ${p.name}`} data-testid="open-project"
                className="group flex min-w-0 flex-1 items-center gap-3 self-stretch py-2.5 pl-4 transition-colors hover:bg-white/[0.03]">
                <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-well text-fg-2"><FolderGit2 className="size-[17px]" /></span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline gap-2"><span className="truncate text-[15px] text-fg group-hover:underline group-hover:decoration-fg-4 group-hover:underline-offset-4">{p.name}</span>{p.extra && <span className="shrink-0 text-[12px] text-fg-3">added</span>}</div>
                  <div className="truncate font-mono text-[11.5px] text-fg-3">{p.rel}</div>
                  <div className={cn("truncate text-[12.5px]", "text-fg-3")}>{hint}</div>
                </div>
                <ChevronRight className="size-4 shrink-0 text-fg-4 transition-colors group-hover:text-fg-2" />
              </a>
              {p.extra && !readOnly && (
                <button type="button" aria-label={`Remove ${p.name}`} onClick={() => void saveSettings({ extra: s.extra.filter((x) => x !== p.path), hidden: s.hidden.filter((x) => x !== p.path) })}
                  className="grid size-9 place-items-center rounded-lg text-fg-3 hover:bg-white/[0.06] hover:text-fg"><X className="size-4" /></button>
              )}
              <Switch checked={!p.hidden} onCheckedChange={(on) => setHidden(p.path, !on)} aria-label={`Show ${p.name}`} disabled={readOnly} />
            </div>
          );
        })}
      </div>
      <form className="flex items-center gap-2 px-4 py-3" onSubmit={(e) => { e.preventDefault(); void add(); }}>
        <input value={path} onChange={(e) => setPath(e.target.value)} placeholder="Add a folder: house/new-thing or /abs/path" disabled={readOnly} data-write
          className="h-10 min-w-0 flex-1 rounded-lg bg-well px-3 font-mono text-[13px] text-fg shadow-[inset_0_0_0_1px_var(--color-line-strong)] outline-none placeholder:font-sans placeholder:text-fg-3 focus:shadow-[inset_0_0_0_1px_var(--color-fg-4)]" />
        <Button type="submit" variant="secondary" size="sm" disabled={!path.trim() || readOnly}>Add</Button>
      </form>
      <Row icon={<RefreshCw />} label="Scan again" hint={busy ? "Reading tickets…" : `${shown} shown of ${view.projects.length}${at ? `, scanned ${at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })}` : ""}, new projects appear by themselves`}>
        <Button variant="secondary" size="sm" disabled={busy} onClick={refresh}>Rescan</Button>
      </Row>
    </Card>
  );
}

/** The coordinator's review of finished Claude tasks (coord_review, MTD-hw6kd1). "shadow" (reviews recorded,
 *  never applied) shows as off with a word saying so; the switch only ever writes "on" or "off". */
function ReviewRow({ mode, set, disabled }: { mode: "on" | "shadow" | "off"; set: (on: boolean) => void; disabled?: boolean }) {
  return (
    <Row label="Review Claude's results before ticking them"
      hint={mode === "shadow" ? "Shadow: each result is reviewed and the verdict shown, but not acted on."
        : "A quick check of each finished task; Claude gets one go at anything clearly missing, and what needs you comes back to you."}>
      <Switch checked={mode === "on"} onCheckedChange={set} aria-label="Review Claude's results before ticking them" disabled={disabled} />
    </Row>
  );
}

/** Sizing new Claude tasks (coord_intake). "split", set by hand (todo settings coord_intake=split), shows as on
 *  and is left alone: the switch is already on, so it can only be turned off. */
function IntakeRow({ mode, set, disabled }: { mode: "size" | "split" | "off"; set: (on: boolean) => void; disabled?: boolean }) {
  return (
    <Row label="Size new tasks (small ones run on Sonnet)"
      hint={mode === "split" ? "On, and big tasks may also be split into parts (set by hand)." : "Before a new Claude task starts, a quick look picks its model and effort."}>
      <Switch checked={mode !== "off"} onCheckedChange={set} aria-label="Size new tasks (small ones run on Sonnet)" disabled={disabled} />
    </Row>
  );
}

/** Sonnet or Opus per task (task_model, todo 6fn9): the sizing picks routine work for Sonnet and hard work for
 *  Opus, chats run on Sonnet, a cheap run that fails or asks for Opus goes on on Opus. Off: the old behaviour. */
function TaskModelRow({ on, set, disabled }: { on: boolean; set: (on: boolean) => void; disabled?: boolean }) {
  return (
    <Row label="Sonnet or Opus per task"
      hint="Routine tasks and chats run on Sonnet, hard ones on Opus; a Sonnet run that fails or asks for Opus goes on on Opus. Each run's first step says why. Off: everything on the default model.">
      <Switch checked={on} onCheckedChange={set} aria-label="Sonnet or Opus per task" disabled={disabled} />
    </Row>
  );
}

/** Follow-through on answered Ask Alex tickets (coord_followup, MTD-t7svgo): an answer no job picks up
 *  gets a quick look that may start a Claude task in its project. */
function FollowupRow({ on, set, disabled }: { on: boolean; set: (on: boolean) => void; disabled?: boolean }) {
  return (
    <Row label="Follow up answered Ask Alex tickets"
      hint="An answer no job picks up gets a quick look, which may start a Claude task in its project to act on it.">
      <Switch checked={on} onCheckedChange={set} aria-label="Follow up answered Ask Alex tickets" disabled={disabled} />
    </Row>
  );
}

/** Show chores (show_chores, todo k030): household chores, tagged #chore, are left out of every list, Today and
 *  the calendar until this is on. Search and a filter naming #chore still find them. Saved on the server, so it
 *  holds on every device. */
function ChoresRow({ on, set, disabled }: { on: boolean; set: (on: boolean) => void; disabled?: boolean }) {
  return (
    <Row label="Show chores"
      hint="Household chores tagged #chore (laundry, toilets, towels) stay out of the lists, Today and the calendar while this is off. Filter by #chore to see them anyway.">
      <Switch checked={on} onCheckedChange={set} aria-label="Show chores" disabled={disabled} />
    </Row>
  );
}

/** Show subtasks (show_subtasks, todo 49fc): off leaves every subtask out of the lists, Today and the calendar, so
 *  only top-level tasks show; a task's own page still lists its subtasks. The same switch is in every screen's menu.
 *  Saved on the server, so it holds on every device. */
function SubtasksRow({ on, set, disabled }: { on: boolean; set: (on: boolean) => void; disabled?: boolean }) {
  return (
    <Row label="Show subtasks"
      hint="Off: the lists, Today and the calendar show only top-level tasks; open a task to see its subtasks. A search still finds them, and one waiting on you still shows. Also in every screen's ⋯ menu.">
      <Switch checked={on} onCheckedChange={set} aria-label="Show subtasks" disabled={disabled} />
    </Row>
  );
}

const MODELS: { v: string | null; label: string }[] =[{ v: null, label: "Default" }, { v: "opus", label: "Opus" }, { v: "sonnet", label: "Sonnet" }, { v: "haiku", label: "Haiku" }];

export function Settings() {
  const ui = useUI();
  const { settings, saveSettings, conn, snapshotAt, version, online, refresh } = useStore();
  const readOnly = !online;
  const phone = ui.layout === "phone";
  const desk = ui.layout === "desktop";
  const s = settings?.settings;
  const lim = (k: string, i: 0 | 1, d: number) => Number(settings?.limits[k]?.[i] ?? d);
  const used = settings?.launches_today ?? 0;
  const pace = settings?.pace;
  const quota = settings?.quota;
  const at = snapshotAt ? new Date(snapshotAt) : null;
  const ok = conn === "live";

  return (
    <div className={cn("mx-auto w-full", phone ? "px-(--pad-x)" : desk ? "max-w-(--wide-max) px-(--pad-x)" : "max-w-(--page-max) px-(--pad-x)")}>
      <ScreenHeader find={false} title="Settings" sub="Saved as you change them" />
      <div className={cn("grid grid-cols-1 gap-8 pb-8", desk && "grid-cols-2 items-start gap-x-8")}>
        <div className="grid grid-cols-1 gap-8">
        {s && <Card title="Lists">
          <ChoresRow on={s.show_chores === "on"} set={(on) => saveSettings({ show_chores: on ? "on" : "off" })} disabled={readOnly} />
          <SubtasksRow on={s.show_subtasks !== "off"} set={(on) => saveSettings({ show_subtasks: on ? "on" : "off" })} disabled={readOnly} />
        </Card>}
        <Card title="Claude jobs" sub="How todo-dispatch runs tasks given to Claude.">
          {!s ? <div className="px-4 py-5 text-[14px] text-fg-3">{ok ? "Loading…" : "Shown when the server is reachable."}</div> : <>
            <Row label="Parallel sessions" hint="Jobs that share a folder never run together."><Stepper value={s.max_parallel} set={(n) => saveSettings({ max_parallel: n })} min={lim("max_parallel", 0, 1)} max={lim("max_parallel", 1, 8)} disabled={readOnly} /></Row>
            <Row label="Quota" hint={quota?.hold ? `Paused: ${quota.hold}.` : `New sessions stop at ${quota?.reserve_pct ?? 90}% of the week; a runaway task or job is paused for your approval. Pace${pace ? `: ${pace.reason}` : ""} (for your information; holds nothing).`}>
              <span className={cn("whitespace-nowrap text-[13px] tnum", "text-fg-3")}>{used} today</span>
            </Row>
            <div className="grid grid-cols-1 gap-2.5 px-4 py-3.5">
              <div>
                <div className="text-[15px] text-fg">Model</div>
                <div className="mt-0.5 text-[13px] text-fg-3">A task's <code className="font-mono text-[12px] text-fg-2">model:</code> tag wins. Default is whatever plain <code className="font-mono text-[12px] text-fg-2">claude</code> runs.</div>
              </div>
              <Segmented value={s.model ?? "default"} set={(v) => saveSettings({ model: v === "default" ? null : v })} options={MODELS.map((m) => ({ v: m.v ?? "default", label: m.label }))} />
            </div>
            {s.coord_review && <ReviewRow mode={s.coord_review} set={(on) => saveSettings({ coord_review: on ? "on" : "off" })} disabled={readOnly} />}
            {s.coord_intake && <IntakeRow mode={s.coord_intake} set={(on) => saveSettings({ coord_intake: on ? "size" : "off" })} disabled={readOnly} />}
            {s.task_model && <TaskModelRow on={s.task_model !== "default"} set={(on) => saveSettings({ task_model: on ? "auto" : "default" })} disabled={readOnly} />}
            {s.coord_followup && <FollowupRow on={s.coord_followup === "on"} set={(on) => saveSettings({ coord_followup: on ? "on" : "off" })} disabled={readOnly} />}
          </>}
        </Card>
        <PebbleCard />
        <Card title="Usage" sub="Where the Claude quota went, and how this app is used (metrics.db). Tap a task to open it.">
          <UsageReportBody />
        </Card>
        </div>
        <div className="grid grid-cols-1 gap-8">
        <Card title="Connection">
          <Row icon={<Server />} label="Server" hint={`${location.host}, ${at ? `list from ${at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })}` : "no list yet"}${version ? `, rev ${version}` : ""}`}>
            <Status ok={ok}>{ok ? "Live" : conn === "offline" ? "Offline" : conn === "login" ? "Signed out" : "Connecting"}</Status>
          </Row>
          <Row icon={<Bot />} label="Dispatcher" hint="todo-dispatch.path starts a job the moment it is given to Claude">
            {settings && <span className="text-[13px] text-fg-2 tnum">{settings.running.length} of {s?.max_parallel} running</span>}
          </Row>
          <Row icon={<RefreshCw />} label="Refresh" hint="The list also updates by itself every few seconds"><Button variant="secondary" size="sm" onClick={refresh}>Refresh now</Button></Row>
        </Card>

        <Card title="Offline log" sub="Every time this app lost the server. A daily job judges each one; Analyze now does it at once.">
          <OfflineLogBody />
        </Card>

        <Card title="This device">
          <Row icon={<KeyRound />} label={conn === "login" ? "Not signed in" : "Signed in"} hint={conn === "login" ? "Open the login link once (README, Server)" : "Ten-year cookie on this browser"} />
          <AdvanceRow />
          <SpacingRows phone={phone} />
          <InstallRow />
        </Card>

        {!phone && (
          <Card title="Keyboard">
            <KeyHintsRow />
            <div className="grid grid-cols-2 gap-x-8 gap-y-2.5 p-4 text-[13.5px]">
              {KEY_SUMMARY.map(([k, l]) => (
                <div key={k} className="flex items-center justify-between gap-3"><span className="text-fg-2">{l}</span><span className="flex gap-1">{k.split(" ").map((p, i) => <Kbd key={i}>{p}</Kbd>)}</span></div>
              ))}
            </div>
            <div className="px-4 py-3">
              <Button variant="secondary" size="sm" onClick={() => ui.setHelp(true)}>All shortcuts<Kbd>?</Kbd></Button>
            </div>
          </Card>
        )}
        <p className="px-1 text-[12px] text-fg-4">Magic to-do v2, build {__BUILD__}</p>
        </div>
      </div>
    </div>
  );
}
