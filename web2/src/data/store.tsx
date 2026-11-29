// The app's data: the server's task list and Claude's runs (kept current by live.ts: the event
// stream, or polling), the actions that change them (each one an API call; Undo goes through the
// server too), Claude settings, the activity of the Claude jobs on screen,
// and the failure notice. Writes are optimistic: the change shows at once as an overlay, the
// server's answer replaces it, and a refresh of the list follows. Task writes that don't need the
// server's answer go through the outbox (outbox.ts): stored on the device, shown at once, sent in
// order, so they work offline too (MTD-khk7q7).
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { addDays, dayOf, friendlyDay, isoTime, nextDue, parse, shortDate, daysBetween } from "@/lib/dates";
import { isReview } from "@/lib/review";
import { planMove, type MovePlan } from "@/lib/moveDay";
import { pinsOf } from "@/lib/pins";
import { carrySortsOver, ownViews, viewRefId, type SavedView, type ViewsReply } from "./views";
import { setViewSorts } from "@/lib/sort";
import { ApiError, OfflineError, del, enc, get, onConnection, post, put, request } from "./api";
import { applyOps, deleteOp, isCreate, loadOps, newOpId, newTaskId, nextOp, putOp, refusedOps, remapOp, stalledOps, unarrived, type QueuedOp } from "./outbox";
import { applyDirty, clearDirty, hiddenTaskIds, isHiddenIn, loadDirty, loadRefs, markDirty, stateIn, storeDirty, storeRefs, withRef, type RefPatch, type RefRow, type RefsReply } from "./refstate";
import { encodeId } from "@/lib/pane";
import { deriveLists, type FolderKey } from "./lists";
import { withFresh, type Fresh } from "./fresh";
import { trackFirstData } from "@/lib/metrics";
import { flushOfflineLog, offlineLog } from "./offlinelog";
import { loadSnapshot, POLL_MS, saveSnapshot, startSync, type Snapshot, type Sync, type Transport } from "./live";
import { toCompletion, toRun, toStep, toTask, type ApiCompletion, type ApiTask } from "./map";
import { applyPlan, moveBody, planPlace, type Spot } from "./order";
import { deriveRuns, indexById, isClaudes, isUnread, NEEDS_ALEX, runFor } from "./selectors";
import type { Activity, ApiRun, Artifact, ChatTicket, ChatView, Completion, DispatchSettings, ListDef, Priority, Run, Step, Task } from "./types";

/** A pop-up: a failure (red, pinned until dismissed: a write refused, a change that couldn't be
 *  applied) or a brief "copied" note. A write that worked shows no notice: the row moves, the phone
 *  buzzes once and a small Undo pill (UndoPill) offers it back for a few seconds; any change, however
 *  far back, can be undone in History (screens/History.tsx). */
export type Notice = { id: number; title: string; detail?: string; tone: "error" | "info" };

/** The last tick, "not today" or archive made here, which the Undo pill can take back (todo bgxn). */
export type Undoable = { id: number; what: string; title: string; undo: () => void; /** a tick of Alex's own task with no timer: the pill offers "How long?" chips for it */ took?: string;
  /** a task just added from the capture box: the pill offers Open, so a new task is never lost in a long list (todo n46f) */ open?: string };

/** live: the last fetch worked. offline: showing the saved list; task writes wait in the outbox.
 *  login: 401. */
/** What Add files a capture under besides its text (UI 16: the view's chips and the terms typed in the box). `typed`: the
 *  line exactly as typed when terms were taken out of `text`; the capture record keeps it. */
export type CaptureOpts = { list?: string | null; parent?: string | null; assignee?: "claude" | null; cwd?: string | null; due?: string | null;
  priority?: Priority; tags?: string[]; every?: string | null; typed?: string | null };
export type Conn = "loading" | "live" | "offline" | "login";

export type Edit = Partial<{
  title: string; notes: string; add_note: string; list: string | null; due: string | null; hide_until: string | null;
  every: string | null; from: "due" | "completion"; tags: string[]; add_tags: string[]; remove_tags: string[];
  assignee: "claude" | null; assignee_cwd: string | null; parent: string | null; priority: Priority;
  blocked_by: string[]; add_blocked_by: string[]; remove_blocked_by: string[];
}>;

export type Store = {
  now: string;
  frozen: boolean;
  conn: Conn;
  /** Nothing can be written: signed out, or no list yet. */
  readOnly: boolean;
  /** The server answers: what needs it (Claude replies, drag order, settings, tickets) works. */
  online: boolean;
  /** Task writes stored on this device, not yet on the server. */
  waiting: number;
  /** This task has a change waiting to be sent. */
  pending: (id: string) => boolean;
  /** A chat's messages still on this device (todo xs4j): `first` its start, `messages` later ones, oldest first.
   *  A message whose step is already in the activity (step.data.op, todo mbag) is left out: it is shown once,
   *  from the server. `sending`: the app is online, so they are on their way, not waiting for the network. */
  chatOutbox: (id: string) => { first: boolean; messages: { op: string; text: string }[]; sending: boolean; stalled: boolean; failed?: string };
  /** Queued writes the server refused when they were sent (changed elsewhere meanwhile, ...). */
  rejected: { op: string; label: string; error: string }[];
  dismissRejected: () => void;
  /** Writes that have waited on this device for more than STALLED_AFTER_MS without reaching the server (online or not):
   *  the app says so, and keeps trying. */
  stalled: number;
  /** Creates (task, capture, chat) the server refused: kept on the device with the reason until Retry or Discard. */
  refused: { op: string; task: string; label: string; error: string }[];
  /** Send the outbox again now, including refused creates. */
  retryOutbox: () => void;
  /** Drop a refused create (and what was queued against it) for good. */
  discardRefused: (op: string) => void;
  snapshotAt: number | null;
  version: string | null;
  tasks: Task[];
  lists: ListDef[];
  /** Project folders and their keys (from PebbleProvider): the lists that have a folder (UI 20, data/lists.ts). */
  folders: FolderKey[];
  setFolders: (f: FolderKey[]) => void;
  runs: Run[];
  /** live: the event stream is open; poll: falling back to polling. */
  transport: Transport;
  activityFor: (task: string) => Activity | undefined;
  /** Keep a task's Claude activity loaded and current while it is on screen (returns the release). */
  watchActivity: (task: string) => () => void;
  /** Load a task's activity once (the Finished list's files). */
  loadActivity: (task: string) => void;
  /** Mark a task's newest finished run seen (or unread again); every device follows through the run event. */
  markSeen: (task: string, seen?: boolean) => void;
  /** Mark every unread finished job seen. */
  markAllSeen: () => void;
  /** Answer Claude: continues the job's session (POST /reply) when it has one, else (no session
   *  to resume) the answer goes into the notes and the task back to Claude. A chat always takes it: before
   *  its first turn has a session the server queues it for after that turn (todo szs8). */
  /** `quote`: the passage the message is about (selected text, docs/design-panes.md F10). */
  reply: (task: string, text: string, files?: number[], quote?: string | null) => Promise<boolean>;
  setModel: (task: string, model: string | null) => void;
  /** Stop the task's running Claude job (or the reply being answered): POST /stop. */
  stop: (task: string) => Promise<boolean>;
  settings: DispatchSettings | null;
  /** Alex's saved views, in display order (GET /api/views); refetched on the `views` live event. */
  views: SavedView[];
  /** The pinned views in Alex's order: the whole navigation (lib/pins.ts). */
  pins: SavedView[];
  /** Every view record, the built-ins too (Today, Claude...). */
  allViews: SavedView[];
  /** The server's views have been fetched since the page loaded (allViews may be a cached copy until then). */
  viewsFresh: boolean;
  /** Make a view, or change the fields given (PUT /api/views/NAME). */
  saveView: (name: string, patch: Partial<Omit<SavedView, "name" | "builtin" | "updated">>) => Promise<boolean>;
  removeView: (name: string) => Promise<boolean>;
  notice: Notice | null;
  /** Per-ref state (docs/design-panes.md 4, 6.3): GET /api/refs, refetched on the `refs` live event, kept on the device. */
  refStates: RefRow[];
  /** Is this ref hidden (`task:ab12`)? `scope`: '' for items, a layout class for chrome. */
  isHiddenRef: (ref: string, scope?: string) => boolean;
  /** Hide or unhide a ref: shown at once, sent (PUT /api/refs/<ref>) now or, offline, when the connection is back. */
  setHidden: (ref: string, hidden: boolean, scope?: string) => Promise<void>;
  /** A ref's remembered layout (`ref_state.state`; F11: `full`, `pop`) in scope; `{}` when none. */
  refStateOf: (ref: string, scope?: string) => Record<string, unknown>;
  /** Replace a ref's `state` in scope (`keepalive`: sent as the window closes). Offline, it is kept and sent later. */
  setRefState: (ref: string, state: Record<string, unknown>, scope?: string, keepalive?: boolean) => Promise<void>;
  task: (id: string) => Task | undefined;
  completionsFor: (id: string) => Completion[] | undefined;
  /** The deliverables of a task and its subtasks, from its detail (loadDetail). */
  artifactsFor: (id: string) => Artifact[] | undefined;
  loadDetail: (id: string) => void;
  complete: (id: string) => void;
  undoDone: (id: string) => void;
  toggle: (id: string) => void;
  snooze: (id: string, until: string) => void;
  unsnooze: (id: string) => void;
  edit: (id: string, body: Edit, optimistic?: Partial<Task>) => Promise<Task | undefined>;
  archive: (id: string) => void;
  /** Start a chat with Claude (POST /api/chats): the new chat's id, or null when it did not start. */
  startChat: (text: string, opts?: { about?: string | null; quote?: string | null; cwd?: string | null; incognito?: boolean; keep_min?: number | null; hold?: boolean; ticket?: ChatTicket; view?: ChatView | null }) => Promise<string | null>;
  /** Change how long an incognito chat is kept idle (PATCH /api/chats/<id>); null: erased when you leave. */
  keepChat: (id: string, keep: number | null) => Promise<boolean>;
  /** Let a chat made with hold start, with the attachment ids sent with its first message (POST /chats/<id>/start). */
  releaseChat: (id: string, files: number[]) => Promise<boolean>;
  /** End an incognito chat and erase it (DELETE /api/chats/<id>): true when it is gone. */
  eraseChat: (id: string, quiet?: boolean) => Promise<boolean>;
  /** Bring an archived task back, with what was archived along with it. */
  unarchive: (id: string) => void;
  move: (id: string, parent: string | null) => void;
  /** Hand order: put tasks somewhere (drag and drop, Ctrl+arrows, "Move to…"), shown at once.
   *  Several ids move in turn. */
  place: (ids: string[], spot: Spot) => void;
  /** Back to due-date order for a task's subtasks (parent) or a list's top level. */
  unorder: (parent: string | null, list: string | null) => void;
  completeMany: (ids: string[]) => void;
  snoozeMany: (ids: string[], until: string) => void;
  /** Move tasks to a day (the Move to… sheet, Select + the strip; the week's drag and Spread later): one `due` write each,
   *  in the outbox, with one Undo pill. A `from: due` repeat only hides until the day (lib/moveDay.ts). */
  moveToDay: (ids: string[], day: string) => void;
  archiveMany: (ids: string[]) => void;
  addSubtask: (parent: string, title: string) => void;
  handBack: (id: string, answer: string) => void;
  /** Save what was typed as a task, exactly as typed (`assignee`: a job typed on the Claude tab). */
  /** Resolves to the new task's id once the capture is in the server's answer or in the outbox; false if it was refused. */
  capture: (text: string, opts?: CaptureOpts) => Promise<string | false>;
  /** Mark these tasks Important ("high"), Someday ("low") or normal (null). */
  setPriority: (ids: string[], priority: Priority) => void;
  runAgain: (id: string) => void;
  saveSettings: (s: Partial<DispatchSettings["settings"]>) => void;
  /** Alex's answer to a runaway-spend pause (quota.py): approve more, or stop it. */
  answerQuota: (key: string, verdict: "approve" | "stop") => Promise<boolean>;
  refresh: () => void;
  dismissNotice: () => void;
  notify: (t: { title: string; detail?: string; tone?: Notice["tone"] }) => void;
  /** Undo one event through the server (a History row's Undo). Resolves true when it was reverted. */
  revertEvent: (id: string) => Promise<boolean>;
  /** Undo the newest event this device made that can still be undone (u, Ctrl+Z). */
  undoLast: () => Promise<boolean>;
  /** What the Undo pill offers back (null: nothing, or its time ran out). */
  lastAction: Undoable | null;
  /** Take back lastAction (the pill's Undo; u and Ctrl+Z while it shows). */
  undoAction: () => void;
  dismissAction: () => void;
  /** After a capture from the app: the pill says "Added · <title>" with Open (go to it) and Undo (archive it). */
  announceAdded: (id: string, title: string) => void;
};

const Ctx = createContext<Store | null>(null);

export const useStore = () => {
  const s = useContext(Ctx);
  if (!s) throw new Error("StoreProvider missing");
  return s;
};
/** The store, or null outside StoreProvider (components/Markdown renders in both). */
export const useStoreMaybe = () => useContext(Ctx);

const FROZEN = new URLSearchParams(location.search).has("freeze");
const SETTINGS_MS = 15000; // while the event stream is down
const SETTINGS_SAFETY_MS = 5 * 60 * 1000; // while it is up: settings changes and run changes arrive as events
const RUNS_POLL_MS = 5000; // the runs list, while the event stream is down
const ACTIVITY_SETTLE_MS = 700; // refetch a watched activity (files, can_reply) after a run changes
const QUEUED_AFTER_MS = 6000; // a write the server hasn't answered by then is reported as kept on the device
const STALLED_AFTER_MS = 15000; // a write still on the device after this long is shown as "not saved to the server yet"
const DRAIN_RETRY_MS = 10000; // while anything waits in the outbox, try to send it this often, whatever the poll says
const OFFLINE_GRACE_MS = 10000; // failed requests for this long before the app says Offline (todo ns24)

const MINE_KEY = "magictodo.my-events";
const VIEWS_KEY = "mt2.views";
const loadViews = (): SavedView[] => { try { const v = JSON.parse(localStorage.getItem(VIEWS_KEY) ?? "[]"); return Array.isArray(v) ? v : []; } catch { return []; } };
const storeViews = (v: SavedView[]) => { try { localStorage.setItem(VIEWS_KEY, JSON.stringify(v)); } catch { /* best-effort */ } };
const loadMine = (): string[] => { try { return JSON.parse(localStorage.getItem(MINE_KEY) ?? "[]"); } catch { return []; } };
/** The one buzz for a change that worked (there is no pop-up). */
// Not before the first tap: Chrome refuses it and logs an error (a task added from the address, d/todo/<text>).
const buzz = () => { try { if (navigator.userActivation?.hasBeenActive !== false) navigator.vibrate?.(12); } catch { /* no haptics */ } };

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

export function StoreProvider({ children: kids }: { children: ReactNode }) {
  const [snap, setSnap] = useState<Snapshot | null>(() => loadSnapshot());
  const [conn, setConn] = useState<Conn>("loading");
  const bootCached = useRef(snap !== null);
  useEffect(() => { if (snap) trackFirstData(bootCached.current); }, [snap]);
  const [overlay, setOverlay] = useState<Record<string, Partial<Task>>>({});
  const [settings, setSettings] = useState<DispatchSettings | null>(null);
  const [details, setDetails] = useState<Record<string, Completion[]>>({});
  const [detailArts, setDetailArts] = useState<Record<string, Artifact[]>>({});
  const [notice, setNotice] = useState<Notice | null>(null);
  const [lastAction, setLastAction] = useState<Undoable | null>(null);
  const lastActionRef = useRef<Undoable | null>(null);
  lastActionRef.current = lastAction;
  const actionId = useRef(0);
  const [clock, setClock] = useState(() => Date.now());
  const [apiRuns, setApiRuns] = useState<Record<string, ApiRun>>({});
  const [activity, setActivity] = useState<Record<string, Activity>>({});
  const [transport, setTransport] = useState<Transport>("poll");
  const [queue, setQueue] = useState<QueuedOp[]>([]);
  const [rejected, setRejected] = useState<Store["rejected"]>([]);
  const queueRef = useRef<QueuedOp[]>([]); // the source of truth; `queue` re-renders
  const opSeq = useRef(0);
  const draining = useRef(false);
  const inflightOp = useRef<string | null>(null);
  const waiters = useRef(new Map<string, (r: Sent) => void>());
  const loaded = useRef<Promise<void> | null>(null);
  const watched = useRef(new Map<string, number>()); // task -> how many views watch it
  const activityRef = useRef(activity);
  activityRef.current = activity;
  const apiRunsRef = useRef(apiRuns);
  apiRunsRef.current = apiRuns;
  const runsTouched = useRef<Set<string> | null>(null); // run keys changed by events while /runs loads
  // Steps that came by event or a reply's answer while an activity fetch of their task was out (task -> fetches
  // out, steps). The fetch's answer can be older than they are; they are merged into it, not lost (MTD-gewesc).
  const stepsInFlight = useRef(new Map<string, { n: number; steps: Step[] }>());
  const lastRunsPoll = useRef(0);
  const settleTimers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const runsRef = useRef<Run[]>([]);
  const noticeId = useRef(0);
  const myEvents = useRef<string[]>(loadMine()); // events this device made, newest last (for u / Ctrl+Z)
  const sync = useRef<Sync | null>(null);
  const fresh = useRef<Fresh>(new Map()); // just-made chats the list has not caught up with (fresh.ts)
  const connRef = useRef(conn);
  connRef.current = conn;

  // loadSettings (below) through a ref, debounced: a burst of run events is one refetch.
  const settingsRef = useRef<() => void>(() => undefined);
  const settingsTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const refreshSettings = () => {
    if (settingsTimer.current) return;
    settingsTimer.current = setTimeout(() => { settingsTimer.current = null; settingsRef.current(); }, 1000);
  };

  const viewsRef = useRef<() => void>(() => undefined);
  const refsRef = useRef<() => void>(() => undefined);

  // --- connection and the list --------------------------------------------------------------
  useEffect(() => {
    // A failed request shows Offline only once nothing has got through for OFFLINE_GRACE_MS (the poll
    // retries every few seconds meanwhile): a slow or restarting server, or a dropped request, used to
    // flash the bar for a moment (todo ns24). No network at all, or no list yet, shows it at once.
    let grace: ReturnType<typeof setTimeout> | null = null;
    const endGrace = () => { if (grace) { clearTimeout(grace); grace = null; } };
    const off = onConnection((k) => {
      if (k === "unauthorised") { endGrace(); setConn("login"); }
      else if (k === "offline") {
        if (!navigator.onLine || connRef.current === "loading") { endGrace(); setConn("offline"); }
        else if (!grace && connRef.current !== "offline") grace = setTimeout(() => { grace = null; setConn("offline"); }, OFFLINE_GRACE_MS);
      } else {
        endGrace();
        setConn((c) => (c === "login" ? c : "live"));
        if (queueRef.current.length && !draining.current) void drain();
      }
    });
    loaded.current = loadOps().then((ops) => {
      const mine = queueRef.current.filter((o) => !ops.some((x) => x.op === o.op));
      opSeq.current = Math.max(opSeq.current, ...ops.map((o) => o.seq), 0);
      qset(() => [...ops, ...mine].sort((a, b) => a.seq - b.seq));
      if (ops.length) void drain();
    }).catch(() => undefined);
    sync.current = startSync({
      onList: (s) => { setSnap({ ...s, tasks: withFresh(s.tasks, fresh.current, Date.now()) }); setConn("live"); },
      onError: () => { /* onConnection already set the state; the next poll retries */ },
      onEvent: (kind, data) => {
        if (kind === "step") return onStep(toStep(data as Step));
        onRun(toRun(data as ApiRun));
        refreshSettings(); // running / waiting change with the runs
      },
      onSettings: () => refreshSettings(),
      onViews: () => viewsRef.current(),
      onRefs: () => refsRef.current(),
      onTransport: (t, fresh) => { setTransport(t); if (fresh && Date.now() - lastRunsPoll.current > 2000) void loadRuns(); },
      onPoll: () => pollRuns(),
    });
    void loadRuns();
    return () => { off(); endGrace(); sync.current?.stop(); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // The offline log (offlinelog.ts, docs/offline-log.md): a spell per time the bar showed, uploaded when back.
  const wasOffline = useRef(false);
  useEffect(() => {
    if (FROZEN) return;
    if (conn === "offline") { offlineLog.open(); wasOffline.current = true; return; }
    if (wasOffline.current) { wasOffline.current = false; offlineLog.close(); }
    if (conn === "live") void flushOfflineLog();
  }, [conn]);

  useEffect(() => {
    if (FROZEN) return;
    const h = setInterval(() => setClock(Date.now()), 15000);
    return () => clearInterval(h);
  }, []);

  // "now" is the server's today (MAGICTODO_TODAY can move it) at this device's time of day, moved
  // on by the days since the list was fetched (a phone offline since yesterday is in today).
  const now = useMemo(() => {
    const local = isoTime(new Date(clock));
    if (!snap?.today) return local;
    const shift = snap.at ? daysBetween(isoTime(new Date(snap.at)), local) : 0;
    return `${shift ? addDays(snap.today, shift) : snap.today}${local.slice(10)}`;
  }, [clock, snap?.today, snap?.at]);

  // The server's list with the outbox's changes laid over it.
  const base = useMemo(() => applyOps(snap?.tasks ?? [], queue).map((t, i) => toTask(t, i)), [snap, queue]);
  const [refRows, setRefRows] = useState<RefRow[] | null>(() => loadRefs());
  // The ref slice is the client's one source of "hidden" once it is known; before that the flag in /api/tasks rows stands.
  const hiddenIds = useMemo(() => (refRows ? hiddenTaskIds(refRows) : null), [refRows]);
  const tasks = useMemo(() => {
    const laid = Object.keys(overlay).length ? base.map((t) => (overlay[t.id] ? { ...t, ...overlay[t.id] } : t)) : base;
    if (!hiddenIds) return laid;
    return laid.map((t) => {
      if (!!t.hidden === hiddenIds.has(t.id)) return t;
      if (hiddenIds.has(t.id)) return { ...t, hidden: true };
      const { hidden: _h, ...rest } = t;
      return rest;
    });
  }, [base, overlay, hiddenIds]);
  const tasksRef = useRef(tasks);
  tasksRef.current = tasks;
  const nowRef = useRef(now);
  nowRef.current = now;

  /** Put a task the server just returned into the list (so the UI doesn't wait for the poll), and
   *  into the device's copy (so a sent offline change stays shown if the network drops again). */
  const merge = useCallback((t: ApiTask | null | undefined) => {
    if (!t || typeof t !== "object" || !("id" in t)) return;
    setSnap((s) => {
      if (!s) return s;
      const i = s.tasks.findIndex((x) => x.id === t.id);
      const tasks = i < 0 ? [...s.tasks, t] : s.tasks.map((x, j) => (j === i ? { ...x, ...t } : x));
      const next = { ...s, tasks };
      saveSnapshot(next);
      return next;
    });
  }, []);

  // --- the outbox: task writes, stored here first, sent in order -----------------------------
  function qset(f: (q: QueuedOp[]) => QueuedOp[]) {
    queueRef.current = f(queueRef.current);
    setQueue(queueRef.current);
  }

  /** Send the queue, oldest first, until it is empty or the server can't be reached. */
  async function drain() {
    if (draining.current || connRef.current === "login") return;
    draining.current = true;
    let sent = 0;
    let stalled = false;
    try {
      for (let o = nextOp(queueRef.current); o; o = nextOp(queueRef.current)) {
        let res: Sent;
        inflightOp.current = o.op;
        try {
          const r = await request<ApiTask>(o.method, o.path, { body: o.body, op: o.op });
          res = { data: r.data as ApiTask };
          noteEvents(r.events);
        } catch (e) {
          if (e instanceof OfflineError || (e instanceof ApiError && e.status === 401)) { stalled = true; break; }
          const cands = e instanceof ApiError && e.candidates.length ? `: ${e.candidates.map((c) => c.title).join(", ")}` : "";
          res = { error: message(e) + cands };
        } finally {
          inflightOp.current = null;
        }
        sent++;
        const gotId = res.data?.id;
        const moved = o.create && gotId && gotId !== o.task ? gotId : null; // the id was taken: the server chose another
        if (o.kind === "reply") {
          const d = res.data as unknown as { run?: ApiRun; step?: Step } | undefined;
          if (d?.run) onRun(toRun(d.run));
          if (d?.step) onStep(toStep(d.step));
        } else if (o.kind === "chat") {
          // The answer is {id}: show the chat as queued until the list has it (fresh.ts).
          if (gotId && o.create) {
            fresh.current.set(gotId, { at: Date.now(), task: { ...o.create, id: gotId } });
            setSnap((s) => (s ? { ...s, tasks: withFresh(s.tasks, fresh.current, Date.now()) } : s));
            // its page asked for its activity while the server did not have it yet (a 404): ask again now
            if (watched.current.has(gotId) && !activityRef.current[gotId]) void fetchActivity(gotId);
          }
        } else if (res.data) merge(res.data);
        if (res.error && isCreate(o) && !waiters.current.has(o.op)) {
          // A create the server refused, made earlier (nobody is waiting on it): never drop it. Keep it on the device with
          // the reason; Retry sends it again, Discard drops it (phone create 4e68 vanished with no trace, 2026-11-28).
          const kept = { ...o, failed: res.error };
          qset((q) => q.map((x) => (x.op === o.op ? kept : x)));
          void putOp(kept).catch(() => undefined);
          notify({ tone: "error", title: "The server refused a change", detail: `${o.label}: ${res.error}` });
          continue;
        }
        const later = queueRef.current.filter((x) => x.op !== o.op);
        const remapped = moved ? later.map((x) => remapOp(x, o.task, moved)) : later;
        qset(() => remapped);
        void deleteOp(o.op).catch(() => undefined);
        if (moved) remapped.forEach((x, i) => { if (x !== later[i]) void putOp(x).catch(() => undefined); });
        if (res.error && !waiters.current.has(o.op)) {
          // Queued earlier (offline): nobody is waiting on it, so keep it listed until dismissed.
          const err = res.error;
          setRejected((r) => [...r, { op: o.op, label: o.label, error: err }]);
          notify({ tone: "error", title: "Couldn't apply a change made offline", detail: `${o.label}: ${err}` });
        }
        waiters.current.get(o.op)?.(res);
        waiters.current.delete(o.op);
      }
    } finally {
      draining.current = false;
      // What is still queued waits for the next time the server answers.
      if (stalled) { for (const [, w] of waiters.current) w({ queued: true }); waiters.current.clear(); }
      if (sent) void sync.current?.kick();
      if (!stalled && nextOp(queueRef.current)) void drain(); // queued while the last one was in flight
    }
  }

  // The outbox is retried on its own while anything waits in it: every DRAIN_RETRY_MS, and when the app comes back to the
  // front or the network returns. Before, it was sent only after a poll got through, so a phone whose polls stalled kept a
  // create on the device with nothing trying (and nothing saying so) for hours.
  useEffect(() => {
    const kick = () => { if (nextOp(queueRef.current) && !draining.current && document.visibilityState === "visible") void drain(); };
    const h = setInterval(kick, DRAIN_RETRY_MS);
    document.addEventListener("visibilitychange", kick);
    window.addEventListener("online", kick);
    window.addEventListener("focus", kick);
    return () => { clearInterval(h); document.removeEventListener("visibilitychange", kick); window.removeEventListener("online", kick); window.removeEventListener("focus", kick); };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const retryOutbox = useCallback(() => {
    qset((q) => q.map((o) => (o.failed ? { ...o, failed: undefined } : o)));
    for (const o of queueRef.current) void putOp(o).catch(() => undefined);
    void drain();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const discardRefused = useCallback((op: string) => {
    const gone = queueRef.current.find((o) => o.op === op);
    if (!gone) return;
    const drop = queueRef.current.filter((o) => o.op === op || o.task === gone.task);
    qset((q) => q.filter((o) => !drop.includes(o)));
    for (const o of drop) void deleteOp(o.op).catch(() => undefined);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // --- Claude runs: the list of run records, and the activity of the jobs on screen -----------
  /** GET /api/runs. Runs an event changed while it was in flight keep the event's version. */
  async function loadRuns() {
    lastRunsPoll.current = Date.now();
    runsTouched.current = new Set();
    try {
      const r = await get<{ runs: ApiRun[] }>("/runs?limit=300&current=1");
      const touched = runsTouched.current ?? new Set<string>();
      setApiRuns((cur) => {
        const next: Record<string, ApiRun> = {};
        for (const x of r.runs.map(toRun)) next[x.key] = touched.has(x.key) && cur[x.key] ? cur[x.key] : x;
        for (const k of touched) if (!next[k] && cur[k]) next[k] = cur[k];
        return next;
      });
    } catch { /* an older server, or offline: jobs fall back to what the tasks say */ }
    finally { runsTouched.current = null; }
  }

  /** Activity of one task: all of it, or only steps after the newest one we have (`more`). */
  async function fetchActivity(task: string, more = false) {
    const have = activityRef.current[task];
    const after = more && have?.steps.length ? have.steps[have.steps.length - 1].id : 0;
    const out = stepsInFlight.current.get(task) ?? { n: 0, steps: [] };
    out.n++;
    stepsInFlight.current.set(task, out);
    try {
      const a = await get<Omit<Activity, "at" | "artifacts"> & { runs: ApiRun[]; steps: Step[]; artifacts?: Artifact[] }>(`/tasks/${enc(task)}/activity${after ? `?after=${after}` : ""}`);
      const runs = a.runs.map(toRun);
      // a step that arrived while this was out (a message just sent) may be newer than the answer
      const steps = upsertSteps(a.steps.map(toStep), out.steps);
      setActivity((m) => {
        const old = m[task];
        const merged = after && old ? upsertSteps(old.steps, steps) : steps;
        return { ...m, [task]: { task, runs, steps: merged, artifacts: a.artifacts ?? [], can_reply: a.can_reply, at: Date.now() } };
      });
      setApiRuns((cur) => {
        const next = { ...cur };
        for (const r of runs) { const { files: _f, ...rest } = r; next[r.key] = { ...rest, last_step: rest.last_step ?? cur[r.key]?.last_step ?? null }; }
        return next;
      });
    } catch {
      // gone or offline: the page shows what it has. Not there yet (a chat drawn before the server made it) but a
      // step of it came meanwhile: it is there now, so ask again.
      if (!more && out.steps.length && watched.current.has(task)) setTimeout(() => void fetchActivity(task), 0);
    } finally { if (--out.n === 0 && stepsInFlight.current.get(task) === out) stepsInFlight.current.delete(task); }
  }

  /** Refetch a watched task's activity shortly (debounced): a run changed, a file was written. */
  function settle(task: string) {
    if (!watched.current.has(task)) return;
    const t = settleTimers.current.get(task);
    if (t) clearTimeout(t);
    settleTimers.current.set(task, setTimeout(() => { settleTimers.current.delete(task); void fetchActivity(task, true); }, ACTIVITY_SETTLE_MS));
  }

  function onStep(st: Step) {
    stepsInFlight.current.get(st.task)?.steps.push(st);
    setApiRuns((cur) => {
      const r = cur[st.run];
      if (!r || (r.last_step && r.last_step.id > st.id)) return cur;
      // A coordinator review step counts but is never the run's live line (server store.last_steps, MTD-hw6kd1).
      if (isReview(st)) return { ...cur, [st.run]: { ...r, steps: r.steps + 1 } };
      return { ...cur, [st.run]: { ...r, last_step: st, steps: r.last_step?.id === st.id ? r.steps : r.steps + 1 } };
    });
    setActivity((m) => {
      const a = m[st.task];
      return a ? { ...m, [st.task]: { ...a, steps: upsertSteps(a.steps, [st]) } } : m;
    });
    // a watched task whose activity is not loaded (its first fetch failed or is out) would drop this step: load it
    if (!activityRef.current[st.task] && watched.current.has(st.task) && !stepsInFlight.current.has(st.task)) void fetchActivity(st.task);
    if (st.kind === "tool" && st.data.file && st.data.ok !== undefined) settle(st.task);
  }

  function onRun(r: ApiRun) {
    runsTouched.current?.add(r.key);
    setApiRuns((cur) => ({ ...cur, [r.key]: { ...r, last_step: cur[r.key]?.last_step ?? r.last_step } }));
    setActivity((m) => {
      const a = m[r.task];
      if (!a) return m;
      const i = a.runs.findIndex((x) => x.key === r.key);
      const runs = i < 0 ? [...a.runs, r] : a.runs.map((x, j) => (j === i ? { ...r, last_step: x.last_step, files: x.files } : x));
      return { ...m, [r.task]: { ...a, runs, can_reply: a.can_reply || !!r.session_id } };
    });
    settle(r.task);
  }

  /** The event stream is down: poll the runs (every RUNS_POLL_MS) and the watched activities. */
  function pollRuns() {
    if (document.visibilityState !== "visible") return;
    if (Date.now() - lastRunsPoll.current >= RUNS_POLL_MS) void loadRuns();
    for (const task of watched.current.keys()) {
      const a = activityRef.current[task];
      const going = (x: ApiRun) => x.status === "running" || x.status === "finishing" || x.replies.some((y) => y.status === "queued");
      const live = a?.runs.some(going) || Object.values(apiRunsRef.current).some((x) => x.task === task && going(x));
      if (live || !a || Date.now() - a.at > POLL_MS * 5) void fetchActivity(task, true);
    }
  }

  const watchActivity = useCallback((task: string) => {
    const n = watched.current.get(task) ?? 0;
    watched.current.set(task, n + 1);
    void fetchActivity(task);
    return () => {
      const m = (watched.current.get(task) ?? 1) - 1;
      if (m > 0) watched.current.set(task, m);
      else watched.current.delete(task);
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const loadActivity = useCallback((task: string) => {
    if (!activityRef.current[task]) void fetchActivity(task);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // --- saved views: fetched when live, again on the `views` event --------------------------------
  const [allViews, setViews] = useState<SavedView[]>(() => loadViews());
  const views = useMemo(() => ownViews(allViews), [allViews]);
  useEffect(() => setViewSorts(allViews), [allViews]);   // the records' sorts are the default of each screen's sort
  const [viewsFresh, setViewsFresh] = useState(false);
  const loadViewsNow = useCallback(async () => {
    try { const r = await get<ViewsReply>("/views"); setViews(r.views); storeViews(r.views); setViewsFresh(true); } catch { /* keep the last copy */ }
  }, []);
  viewsRef.current = () => { if (document.visibilityState === "visible") void loadViewsNow(); };
  useEffect(() => { if (conn === "live") void loadViewsNow(); }, [conn, loadViewsNow]);

  // --- per-ref state (Hide): fetched when live, again on the `refs` event; writes not yet sent are kept and resent ---
  const dirty = useRef(loadDirty());
  const refRowsRef = useRef(refRows);
  refRowsRef.current = refRows;
  // `keepalive`: a write made as the window closes (a pop-out's size, F11) still reaches the server.
  const sendRef = useCallback(async (ref: string, p: RefPatch, scope: string, keepalive = false): Promise<boolean> => {
    try {
      const r = await request<unknown>("PUT", `/refs/${ref.slice(0, ref.indexOf(":") + 1)}${encodeId(ref.slice(ref.indexOf(":") + 1))}`, { body: scope ? { ...p, scope } : p, keepalive });
      noteEvents(r.events);   // a task's hide / unhide is an event (Panes F5): u and Ctrl+Z take it back
      dirty.current = clearDirty(dirty.current, ref, scope, p); storeDirty(dirty.current);
      return true;
    } catch (e) {
      if (e instanceof ApiError) {   // refused (an unknown task, a bad ref): drop the write and show the server's state again
        dirty.current = clearDirty(dirty.current, ref, scope, p); storeDirty(dirty.current);
        if (p.hidden !== undefined) {
          const rows = withRef(refRowsRef.current ?? [], ref, { hidden: !p.hidden }, scope);
          refRowsRef.current = rows; setRefRows(rows); storeRefs(rows);
          notify({ tone: "error", title: p.hidden ? "Couldn't hide that" : "Couldn't unhide that", detail: message(e) });
        }   // a remembered layout (state) is a nicety: the next fetch shows the server's again, with no notice
      }
      return false;   // offline: stays dirty, sent when the connection is back
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const loadRefsNow = useCallback(async () => {
    try {
      for (const { ref, scope, ...p } of Object.values(dirty.current)) await sendRef(ref, p, scope);   // before the refetch, so it doesn't undo them
      const r = await get<RefsReply>("/refs");
      if (!r || !Array.isArray(r.refs)) return;
      const rows = applyDirty(r.refs, dirty.current);
      setRefRows(rows); storeRefs(rows);
    } catch { /* keep the last copy */ }
  }, [sendRef]);
  refsRef.current = () => { if (document.visibilityState === "visible") void loadRefsNow(); };
  useEffect(() => { if (conn === "live") void loadRefsNow(); }, [conn, loadRefsNow]);
  const isHiddenRef = useCallback((ref: string, scope = "") => isHiddenIn(refRows ?? [], ref, scope), [refRows]);
  // The navigation's pins (bar, rail, sidebar, Browse, the g chords): a view hidden with Hide leaves them (design-panes F6).
  const pins = useMemo(() => pinsOf(allViews).filter((v) => !isHiddenRef(`view:${viewRefId(v)}`)), [allViews, isHiddenRef]);
  const writeRef = useCallback(async (ref: string, p: RefPatch, scope: string, keepalive = false) => {
    const rows = withRef(refRowsRef.current ?? [], ref, p, scope);
    refRowsRef.current = rows; setRefRows(rows); storeRefs(rows);
    dirty.current = markDirty(dirty.current, ref, scope, p); storeDirty(dirty.current);
    if (connRef.current === "login") return;
    if (connRef.current !== "offline") await sendRef(ref, p, scope, keepalive);
  }, [sendRef]);
  const setHidden = useCallback((ref: string, hidden: boolean, scope = "") => writeRef(ref, { hidden }, scope), [writeRef]);
  const refStateOf = useCallback((ref: string, scope = "") => stateIn(refRows ?? [], ref, scope), [refRows]);
  const setRefState = useCallback((ref: string, state: Record<string, unknown>, scope = "", keepalive = false) => writeRef(ref, { state }, scope, keepalive), [writeRef]);
  const carried = useRef(false);
  // --- settings (Claude dispatch), refreshed slowly; they carry the running jobs ------------
  const loadSettings = useCallback(async () => {
    try { setSettings(await get<DispatchSettings>("/settings")); } catch { /* shown as unknown */ }
  }, []);
  settingsRef.current = () => { if (document.visibilityState === "visible") void loadSettings(); };
  useEffect(() => {
    if (conn !== "live") return;
    void loadSettings();
    const h = setInterval(() => document.visibilityState === "visible" && loadSettings(),
      transport === "sse" ? SETTINGS_SAFETY_MS : SETTINGS_MS);
    return () => clearInterval(h);
  }, [conn, loadSettings, snap?.version, transport]);

  // --- failures and the write helper ---------------------------------------------------------
  const notify = useCallback((t: { title: string; detail?: string; tone?: Notice["tone"] }) => setNotice({ tone: "info", ...t, id: ++noticeId.current }), []);
  function noteEvents(ids: string[]) {
    if (!ids.length) return;
    myEvents.current = [...myEvents.current, ...ids].slice(-200);
    try { localStorage.setItem(MINE_KEY, JSON.stringify(myEvents.current)); } catch { /* no storage: u works until a reload */ }
  }

  /** A task write through the outbox: `{data}` (the server's task), `{queued}` (stored on this device,
   *  sent when the server answers), `{cancelled}` (it undid a write still waiting), or `{error}`
   *  (refused; already shown). `noWait`: answer `{queued}` as soon as it is stored, without waiting for
   *  the server, for a write whose draft is already enough to show (a new chat, todo sb04). */
  const send = useCallback(async (o: Omit<QueuedOp, "op" | "seq" | "queued">, inverse?: QueuedOp["kind"], noWait = false): Promise<Sent> => {
    if (connRef.current === "login") {
      notify({ tone: "error", title: "Not signed in", detail: "Nothing was changed." });
      return { error: "Not signed in" };
    }
    await loaded.current;
    if (inverse) {
      // Undoing something that hasn't been sent yet: drop it instead of sending both.
      const mine = queueRef.current.filter((x) => x.task === o.task);
      const last = mine[mine.length - 1];
      if (last && last.kind === inverse && last.op !== inflightOp.current) {
        qset((q) => q.filter((x) => x.op !== last.op));
        void deleteOp(last.op).catch(() => undefined);
        return { cancelled: true };
      }
    }
    const op: QueuedOp = { ...o, op: newOpId(), seq: ++opSeq.current, queued: isoTime(new Date()) };
    qset((q) => [...q, op]);
    await putOp(op).catch(() => undefined); // no IndexedDB: kept in memory, still sent while open
    const done = new Promise<Sent>((res) => waiters.current.set(op.op, res));
    void drain(); // offline too: the network may be back; a failure leaves it queued
    // Don't wait long for a request that may hang until its timeout: it is safe on the device.
    // Offline (or still connecting) it counts as queued at once; online, after QUEUED_AFTER_MS.
    const wait = connRef.current === "live" && !noWait ? QUEUED_AFTER_MS : 0;
    const r = await Promise.race([done, new Promise<Sent>((res) => setTimeout(() => res({ queued: true }), wait))]);
    if (r.queued) waiters.current.delete(op.op); // a later refusal goes to `rejected`
    if ("error" in r) notify({ tone: "error", title: "Couldn't save that", detail: r.error });
    else if (!("cancelled" in r)) buzz();
    return r;
  }, [notify]); // eslint-disable-line react-hooks/exhaustive-deps

  /** The writes to this task still waiting in the outbox. */
  const queuedFor = (id: string) => queueRef.current.filter((x) => x.task === id);
  const taskOp = (kind: QueuedOp["kind"], id: string, label: string, extra: Partial<QueuedOp> = {}): Omit<QueuedOp, "op" | "seq" | "queued"> =>
    ({ kind, method: "POST", path: `/tasks/${enc(id)}/${kind}`, body: {}, task: id, label: `${label} “${find(id)?.title ?? id}”`, ...extra });

  /** `hold`: keep the optimistic overlay until the list has been fetched again (a move renumbers
   *  other tasks too, and only the moved one comes back in the answer). */
  const write = useCallback(async <T,>(fn: () => Promise<T>, optimistic?: Record<string, Partial<Task>>, hold = false, failed = "Couldn't save that"): Promise<T | undefined> => {
    if (connRef.current === "offline" || connRef.current === "login") {
      notify({ tone: "error", title: connRef.current === "login" ? "Not signed in" : "Offline: this needs the server", detail: "Nothing was changed." });
      return undefined;
    }
    const ids = Object.keys(optimistic ?? {});
    if (ids.length) setOverlay((o) => ({ ...o, ...optimistic }));
    try {
      const r = await fn();
      merge(r as ApiTask);
      return r;
    } catch (e) {
      const cands = e instanceof ApiError && e.candidates.length ? `: ${e.candidates.map((c) => c.title).join(", ")}` : "";
      notify({ tone: "error", title: e instanceof OfflineError ? "Offline: not saved" : failed, detail: message(e) + cands });
      return undefined;
    } finally {
      if (hold) await sync.current?.kick(true).catch(() => undefined);
      if (ids.length) setOverlay((o) => { const n = { ...o }; ids.forEach((id) => { if (o[id] === optimistic?.[id]) delete n[id]; }); return n; });
      if (!hold) void sync.current?.kick();
    }
  }, [merge, notify]);

  const find = (id: string) => tasksRef.current.find((t) => t.id === id);

  // --- task actions ---------------------------------------------------------------------------
  /** Optimistic "not done": a one-off reopens; a repeating task's old due date only the server knows. */
  const undoPatch = (t: Task | undefined): Partial<ApiTask> | undefined => (t && !t.repeat ? { status: "open", completed: null } : undefined);

  const undoTick = (id: string) => send(taskOp("undo", id, "Undo the tick of", { patch: undoPatch(find(id)) }), "done");
  const undoDone = useCallback(async (id: string) => {
    await undoTick(id);
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  // --- the Undo pill: the last tick, "not today" or archive, offered back for a few seconds ---
  /** Do `go` to each id and offer the lot back through the pill; Undo runs `back` on each one that
   *  wasn't refused (an inverse op, so one still waiting in the outbox is simply dropped). */
  async function undoable(what: string, ids: string[], go: (id: string) => Promise<Sent> | undefined, back: (id: string) => Promise<unknown>, took?: string) {
    if (!ids.length) return;
    const refused = new Set<string>();
    const first = find(ids[0])?.title ?? "";
    const id = ++actionId.current;
    setLastAction({
      id, what: ids.length > 1 ? `${what} ${ids.length}` : what, title: ids.length > 1 ? "" : first,
      undo: () => { for (const x of ids) if (!refused.has(x)) void back(x); },
      ...(took ? { took } : {}),
    });
    const rs = await Promise.all(ids.map(async (x) => { const r = await go(x); if (!r || "error" in r) refused.add(x); return r; }));
    if (rs.every((r) => !r || "error" in r)) setLastAction((a) => (a?.id === id ? null : a));
  }
  const undoAction = useCallback(() => {
    const a = lastActionRef.current;
    if (!a) return;
    setLastAction(null);
    a.undo();
  }, []);
  // Stable on purpose: the pill's and the note's timers restart whenever these change, and the
  // store's value changes many times a second while a Claude job streams (todo yz5q: the pill
  // never went away).
  const dismissAction = useCallback(() => setLastAction(null), []);
  const announceAdded = useCallback((task: string, title: string) => {
    setLastAction({ id: ++actionId.current, what: "Added", title, open: task, undo: () => void archiveOp(task) });
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps
  const dismissNotice = useCallback(() => setNotice(null), []);

  const complete = useCallback(async (id: string) => {
    const t = find(id);
    if (!t) return;
    await undoable("Done", [id], () => send(doneOp(t, dayOf(nowRef.current))), undoTick, !t.started && !isClaudes(t, indexById(tasksRef.current)) ? id : undefined);
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  /** A tick as a queued write: when it was ticked (the next due date counts from then, however late
   *  it is sent) and, for a repeating task, the due date it had, so a tick that reaches the server
   *  after the task was done elsewhere (Keep, voice) is refused rather than counted twice. */
  function doneOp(t: Task, today: string) {
    const next = t.repeat ? nextDue(t, today) : null;
    const patch: Partial<ApiTask> = next ? { due: next, hide_until: next, completed: nowRef.current } : { status: "done", completed: nowRef.current };
    const body: Record<string, unknown> = { at: nowRef.current };
    // The due the server has: unknown when an earlier queued write changed it here.
    if (t.repeat && !queuedFor(t.id).some((x) => x.patch && "due" in x.patch)) body.expect_due = t.due;
    return taskOp("done", t.id, "Tick", { body, patch });
  }

  const toggle = useCallback((id: string) => {
    const t = find(id);
    if (!t) return;
    if (t.status === "done") { setLastAction(null); void undoTick(id); }
    else void complete(id);
  }, [send, complete]); // eslint-disable-line react-hooks/exhaustive-deps

  const unsnoozeOp = (id: string) => send(taskOp("unsnooze", id, "Unsnoozed:", { patch: { hide_until: null } }), "snooze");
  const unsnooze = useCallback(async (id: string) => {
    await unsnoozeOp(id);
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  const snoozeOp = (id: string, until: string) => send(taskOp("snooze", id, "Snoozed:", { body: { until }, patch: { hide_until: until } }));
  const snooze = useCallback(async (id: string, until: string) => {
    if (!find(id)) return;
    await undoable("Snooze", [id], (x) => snoozeOp(x, until), unsnoozeOp);
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  const edit = useCallback(async (id: string, body: Edit, optimistic?: Partial<Task>) => {
    const simple: Partial<Task> = {};
    for (const k of ["title", "notes", "list", "tags", "assignee", "assignee_cwd", "parent", "priority"] as const) {
      if (k in body) (simple as Record<string, unknown>)[k] = body[k];
    }
    // Blockers: the same replace / add / remove the server takes, applied to the list we have.
    if (body.blocked_by) simple.blocked_by = body.blocked_by;
    else if (body.add_blocked_by || body.remove_blocked_by) {
      const drop = new Set(body.remove_blocked_by ?? []);
      const cur = (find(id)?.blocked_by ?? []).filter((x) => !drop.has(x));
      simple.blocked_by = [...cur, ...(body.add_blocked_by ?? []).filter((x) => !cur.includes(x))];
    }
    const r = await send(taskOp("edit", id, "Change", { method: "PATCH", path: `/tasks/${enc(id)}`, body, patch: { ...simple, ...optimistic } as Partial<ApiTask> }));
    if ("data" in r && r.data) return toTask(r.data, find(id)?.order ?? 0);
    return "queued" in r ? find(id) : undefined;
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  const archiveOp = (id: string) => send(taskOp("archive", id, "Archive", { patch: { archived: nowRef.current } }));
  // Optimistic: the task and what was archived along with it (same stamp) come back at once.
  const unarchiveOp = (id: string) => send(taskOp("unarchive", id, "Unarchive", { patch: { archived: null } }), "archive");
  const archive = useCallback(async (id: string) => {
    await undoable("Archived", [id], archiveOp, unarchiveOp);
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  const unarchive = useCallback(async (id: string) => {
    setLastAction(null);
    await unarchiveOp(id);
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  const move = useCallback((id: string, parent: string | null) => {
    void send(taskOp("move", id, "Move", { body: { parent }, patch: { parent } }));
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Undo one event through the server (History's Undo, u, Ctrl+Z). Fields changed again since stay
   *  as they are and are named in a brief note. */
  const revertEvent = useCallback(async (id: string) => {
    const r = await write(() => post<{ skipped: { title: string; field: string }[] }>(`/events/${enc(id)}/revert`), undefined, false, "Couldn't undo that");
    if (!r) return false;
    buzz();
    if (r.skipped?.length) notify({ title: "Undone, except what changed since", detail: [...new Set(r.skipped.map((x) => x.field))].join(", ") });
    return true;
  }, [write, notify]);

  const undoLast = useCallback(async () => {
    if (connRef.current !== "live") return false;
    // A write still on its way (the server may have it already) names its event only when it is answered.
    for (let i = 0; i < 50 && queueRef.current.length; i++) await new Promise((r) => setTimeout(r, 100));
    if (!myEvents.current.length) return false;
    try {
      const h = await get<{ events: { id: string; undoable: boolean }[] }>("/history?limit=60&mine=1");
      const row = h.events.find((e) => e.undoable && myEvents.current.includes(e.id));
      return row ? await revertEvent(row.id) : false;
    } catch { return false; }
  }, [revertEvent]);

  const place = useCallback(async (ids: string[], spot: Spot) => {
    let plan = tasksRef.current;
    // Each task lands after the previous one (a selection keeps its order).
    let at: Spot = spot;
    for (const id of ids) {
      const p = planPlace(plan, id, at);
      plan = applyPlan(plan, p);
      const r = await write(async () => {
        const res = await request<ApiTask>("POST", `/tasks/${enc(id)}/move`, { body: moveBody(at) });
        noteEvents(res.events);
        return res.data as ApiTask;
      }, p, true);
      if (!r) break;
      buzz();
      if (!("into" in at)) at = { after: id };
    }
  }, [write]); // eslint-disable-line react-hooks/exhaustive-deps

  const unorder = useCallback(async (parent: string | null, list: string | null) => {
    const group = tasksRef.current.filter((t) => !t.archived && t.parent === parent && (parent !== null || (t.list || null) === (list || null)));
    const r = await write(async () => {
      const res = await request<{ tasks: ApiTask[] }>("POST", "/unorder", { body: { parent, list } });
      noteEvents(res.events);
      return res.data;
    }, Object.fromEntries(group.map((t) => [t.id, { position: null }])), true);
    if (r) buzz();
  }, [write]); // eslint-disable-line react-hooks/exhaustive-deps

  const completeMany = useCallback(async (ids: string[]) => {
    const today = dayOf(nowRef.current);
    const open = ids.map(find).filter((t): t is Task => !!t && t.status !== "done");
    await undoable("Done", open.map((t) => t.id), (id) => send(doneOp(open.find((t) => t.id === id)!, today)), undoTick);
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  const snoozeMany = useCallback(async (ids: string[], until: string) => {
    await undoable("Snooze", ids, (id) => snoozeOp(id, until), unsnoozeOp);
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  const moveToDay = useCallback(async (ids: string[], day: string) => {
    const today = dayOf(nowRef.current);
    const plans = new Map<string, { plan: MovePlan; due: string | null; hide: string | null }>();
    let skipped = 0;
    for (const id of ids) {
      const t = find(id);
      const plan = t && planMove(t, day, today);
      if (t && plan && plan.kind !== "none") plans.set(id, { plan, due: t.due, hide: t.hide_until });
      else skipped++;
    }
    if (skipped) notify({ title: skipped === ids.length ? "Nothing moved" : `${skipped} not moved`, detail: day < today ? "That day is past." : "Already there, or a repeat that keeps its dates." });
    const editOp = (id: string, body: Edit, patch: Partial<ApiTask>) => send(taskOp("edit", id, "Move", { method: "PATCH", path: `/tasks/${enc(id)}`, body, patch }));
    await undoable(`Moved to ${shortDate(day)}`, [...plans.keys()], (id) => {
      const { plan } = plans.get(id)!;
      return plan.kind === "due" ? editOp(id, { due: plan.due }, { due: plan.due, hide_until: plan.hide_until }) : plan.kind === "snooze" ? send(taskOp("snooze", id, "Snoozed:", { body: { until: plan.hide_until }, patch: { hide_until: plan.hide_until } })) : undefined;
    }, (id) => {
      const { plan, due, hide } = plans.get(id)!;
      return editOp(id, plan.kind === "due" ? { due, hide_until: hide } : { hide_until: hide }, plan.kind === "due" ? { due, hide_until: hide } : { hide_until: hide });
    });
  }, [send, notify]); // eslint-disable-line react-hooks/exhaustive-deps

  const archiveMany = useCallback(async (ids: string[]) => {
    await undoable("Archived", ids, archiveOp, unarchiveOp);
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  /** A new task as it will look until the server answers (its id is the one the server is asked to use). */
  const draft = (id: string, title: string, f: Partial<ApiTask> = {}): ApiTask => ({
    id, title, notes: "", parent: null, list: null, tags: [], due: null, hide_until: null, repeat: null, status: "open",
    created: nowRef.current, completed: null, archived: null, assignee: null, assignee_cwd: null, assignee_result: null,
    capture: null, priority: null, position: null, ...f,
  });
  const freeId = () => newTaskId((x) => tasksRef.current.some((t) => t.id === x));

  const addSubtask = useCallback((parent: string, title: string) => {
    const id = freeId();
    const list = find(parent)?.list ?? null;
    void send({ kind: "add", method: "POST", path: "/tasks", body: { title, parent, id }, task: id, label: `Add “${title}”`, create: draft(id, title, { parent, list }) });
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  /** A handed-back job: Alex's answer goes into the notes and the task goes back to Claude,
   *  which starts a fresh cycle (todo-dispatch; the reply box that resumes the same session
   *  is MTD-oa3tnh). */
  const handBack = useCallback(async (id: string, answer: string) => {
    const t = find(id);
    const note = `[${dayOf(nowRef.current)} Alex] ${answer}`;
    await send(taskOp("edit", id, "Answer", {
      path: `/tasks/${enc(id)}/answer`,
      body: { text: answer },
      patch: { assignee: "claude", tags: (t?.tags ?? []).filter((g) => g !== NEEDS_ALEX), notes: t?.notes ? `${t.notes}\n${note}` : note },
    }));
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  const reply = useCallback(async (id: string, text: string, files?: number[], quote?: string | null) => {
    const job = runFor(runsRef.current, id);
    const msg = text.trim();
    if (!msg) return false;
    const isChat = !!find(id)?.chat;
    const q = quote?.trim() ? { quote: quote.trim() } : {};
    if (!job?.session && !isChat) { await handBack(id, q.quote ? `> ${q.quote.split("\n").join("\n> ")}\n\n${msg}` : msg); return true; }
    if (!files?.length) {
      // Through the outbox (todo xs4j): offline it waits on the device and is sent when the server
      // answers; the chat shows it as waiting meanwhile. Its answer (run, step) is read in drain.
      const r = await send({ kind: "reply", method: "POST", path: `/tasks/${enc(id)}/reply`, body: { text: msg, ...q }, task: id,
        label: `Message “${find(id)?.title ?? id}”` });
      return !("error" in r);
    }
    // run is null for a chat message sent before the dispatcher made its first run (todo szs8)
    const r = await write(() => post<{ run: ApiRun | null; reply: unknown; step: Step }>(`/tasks/${enc(id)}/reply`, { text: msg, files, ...q }));
    if (!r) return false;
    if (r.run) onRun(toRun(r.run));
    onStep(toStep(r.step));
    return true;
  }, [write, handBack, send]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Seen state is the server's (POST /seen); the screen changes at once and goes back if it is refused. */
  const markSeen = useCallback(async (id: string, seen = true) => {
    const mine = Object.values(apiRunsRef.current).filter((r) => r.task === id && r.status !== "running" && r.status !== "finishing").sort((a, b) => (a.started ?? "").localeCompare(b.started ?? "")).pop();
    if (!mine || !!mine.seen === seen) return;
    const before = mine.seen;
    setApiRuns((cur) => ({ ...cur, [mine.key]: { ...cur[mine.key], seen: seen ? nowRef.current : null } }));
    try {
      const r = await post<{ run: ApiRun }>(`/tasks/${enc(id)}/${seen ? "seen" : "unseen"}`);
      onRun(toRun(r.run));
    } catch {
      setApiRuns((cur) => (cur[mine.key] ? { ...cur, [mine.key]: { ...cur[mine.key], seen: before } } : cur));
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const markAllSeen = useCallback(() => {
    for (const r of runsRef.current) if (isUnread(r)) void markSeen(r.task, true);
  }, [markSeen]);

  const stop = useCallback(async (id: string) => {
    const t = find(id);
    const r = await write(() => post<{ run: ApiRun; outcome: "stopped" | "finished" }>(`/tasks/${enc(id)}/stop`));
    if (!r) return false;
    onRun(toRun(r.run));
    settle(id);
    if (r.outcome === "finished") notify({ title: t?.title ?? r.run.title, detail: "It finished before Stop got there" });
    return true;
  }, [write, notify]); // eslint-disable-line react-hooks/exhaustive-deps

  const setModel = useCallback((id: string, model: string | null) => {
    const t = find(id);
    if (!t) return;
    const tags = [...t.tags.filter((g) => !g.startsWith("model:")), ...(model ? [`model:${model}`] : [])];
    void send(taskOp("edit", id, "Set the model of", { path: `/tasks/${enc(id)}/model`, body: { model }, patch: { tags } }));
  }, [send]);

  // --- details (completion history) -------------------------------------------------------
  const loadDetail = useCallback(async (id: string) => {
    try {
      const d = await get<ApiTask & { completions: ApiCompletion[]; artifacts?: Artifact[] }>(`/tasks/${enc(id)}`);
      setDetails((m) => ({ ...m, [id]: d.completions.map((c) => toCompletion(id, c)) }));
      setDetailArts((m) => ({ ...m, [id]: d.artifacts ?? [] }));
    } catch { /* offline or gone: the page shows what it has */ }
  }, []);

  // --- capture ------------------------------------------------------------------------------
  const capture = useCallback(async (text: string, opts?: CaptureOpts) => {
    // Saved exactly as typed: the task shows at once and nothing changes it afterwards.
    const raw = text.trim();
    if (!raw) return false as const;
    const id = freeId();
    const body: Record<string, string | string[]> = { text: raw, id, time: nowRef.current };
    const typed = opts?.typed?.trim() && opts.typed.trim() !== raw ? opts.typed.trim() : null;   // the line as typed, terms and all (UI 16)
    if (typed) body.typed = typed;
    const tags = [...new Set((opts?.tags ?? []).filter((x) => x.trim()))];
    if (tags.length) body.tags = tags;
    if (opts?.every) body.every = opts.every;
    if (opts?.list) body.list = opts.list;
    if (opts?.parent) body.parent = opts.parent;
    if (opts?.assignee) body.assignee = opts.assignee;
    if (opts?.cwd) body.assignee_cwd = opts.cwd;   // a job given on a project's page runs in its folder
    if (opts?.priority) body.priority = opts.priority;
    const due = opts?.due === "today" ? dayOf(nowRef.current) : opts?.due || null;   // "today" or a day (the calendar's + in a day header)
    if (due) body.due = due;
    const parent = opts?.parent ?? null;
    const { title, notes } = titleAndNotes(raw);
    const create = draft(id, title, {
      notes, parent, list: opts?.list ?? (parent ? find(parent)?.list ?? null : null), assignee: opts?.assignee ?? null, assignee_cwd: opts?.cwd ?? null, due, priority: opts?.priority ?? null,
      ...(tags.length ? { tags: tags.sort() } : {}),
      capture: { id: "", text: typed ?? raw, source: "web", time: nowRef.current },
    });
    const r = await send({ kind: "capture", method: "POST", path: "/capture", body, task: id, label: `Add “${title}”`, create });
    return "error" in r ? false as const : id;
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  const startChat = useCallback(async (text: string, opts?: { about?: string | null; quote?: string | null; cwd?: string | null; incognito?: boolean; keep_min?: number | null; hold?: boolean; ticket?: ChatTicket; view?: ChatView | null }) => {
    const body: Record<string, string | boolean | number | ChatTicket | ChatView> = { text: text.trim() };
    if (opts?.about) body.about = opts.about;
    if (opts?.ticket) body.ticket = opts.ticket;
    if (opts?.view && !opts.about) body.view = opts.view;   // a list: its name, filter and ids (UI 15b)
    if ((opts?.about || opts?.ticket || body.view) && opts?.quote?.trim()) body.quote = opts.quote;   // the passage Alex means (todo cyfk, UI 15b)
    if (opts?.cwd) body.cwd = opts.cwd;
    if (opts?.incognito) body.incognito = true;
    if (opts?.incognito && opts.keep_min) body.keep_min = opts.keep_min;
    if (opts?.hold) body.hold = true;
    if (!body.text) return null;
    const title = (body.text as string).split("\n")[0].trim().slice(0, 80);   // chat.py TITLE_MAX
    const shown = (id: string) => draft(id, title, {
      notes: body.text as string, assignee: "claude", assignee_cwd: (body.cwd as string) ?? null,
      chat: { about: (body.about as string) ?? null, ...(body.quote ? { quote: body.quote as string } : {}), ...(opts?.ticket ? { ticket: opts.ticket } : {}), ...(body.view ? { view: body.view as ChatView } : {}), ...(opts?.incognito ? { incognito: true, ...(opts.keep_min ? { keep_min: opts.keep_min } : {}) } : {}), ...(opts?.hold ? { hold: true } : {}) } });
    if (!opts?.incognito && !opts?.hold) {
      // A plain chat goes through the outbox with the id made here (todo xs4j): offline it is kept on
      // the device, shown at once, and started when the server answers. Incognito chats leave nothing
      // on the device, and a chat with files needs them uploaded, so those still need the server.
      // Online too it opens as soon as it is stored, not when the server answers (about 2 s, todo
      // sb04): the server keeps the id made here, and a refusal still comes back through `rejected`.
      const id = freeId();
      const r = await send({ kind: "chat", method: "POST", path: "/chats", body: { ...body, id }, task: id, label: `Chat “${title}”`, create: shown(id) }, undefined, true);
      if ("error" in r) return null;
      return (r.data?.id as string | undefined) ?? id;
    }
    if (connRef.current === "offline" || connRef.current === "login") {
      notify({ tone: "error", title: "Offline: this chat needs the server", detail: opts?.incognito ? "Incognito chats aren't kept on the phone. Nothing was sent." : "Files can't be sent offline. Nothing was sent." });
      return null;
    }
    let r: { id: string } | undefined;
    try { r = await post<{ id: string }>("/chats", body); }
    catch (e) { notify({ tone: "error", title: "Couldn't start the chat", detail: message(e) }); return null; }
    if (!r?.id) return null;
    // Show it at once, as chat.create made it, and keep it through list fetches that started
    // before the POST (todo 3skc: "That chat isn't on this list (yet)." on the second chat).
    fresh.current.set(r.id, { at: Date.now(), task: shown(r.id) });
    setSnap((s) => (s ? { ...s, tasks: withFresh(s.tasks, fresh.current, Date.now()) } : s));
    void sync.current?.kick(true);
    return r.id;
  }, [notify, send]); // eslint-disable-line react-hooks/exhaustive-deps

  const releaseChat = useCallback(async (id: string, files: number[]) => {
    try { await post(`/chats/${enc(id)}/start`, { files }); }
    catch (e) { notify({ tone: "error", title: "Couldn't start the chat", detail: message(e) }); return false; }
    void sync.current?.kick(true);
    return true;
  }, [notify]); // eslint-disable-line react-hooks/exhaustive-deps

  const keepChat = useCallback(async (id: string, keep: number | null) => {
    try { await request("PATCH", `/chats/${enc(id)}`, { body: { keep_min: keep } }); }
    catch (e) { notify({ tone: "error", title: "Couldn't change how long the chat is kept", detail: message(e) }); return false; }
    setSnap((s) => (s ? { ...s, tasks: s.tasks.map((t) => (t.id === id && t.chat ? { ...t, chat: { ...t.chat, keep_min: keep } } : t)) } : s));
    void sync.current?.kick(true);
    return true;
  }, [notify]); // eslint-disable-line react-hooks/exhaustive-deps

  const eraseChat = useCallback(async (id: string, quiet = false) => {
    if (connRef.current === "offline" || connRef.current === "login") {
      if (!quiet) notify({ tone: "error", title: "Offline: erasing needs the server", detail: "Nothing was erased." });
      return false;
    }
    try { await request("DELETE", `/chats/${enc(id)}`); }
    catch (e) { if (!quiet) notify({ tone: "error", title: "Couldn't erase the chat", detail: message(e) }); return false; }
    fresh.current.delete(id);
    setSnap((s) => (s ? { ...s, tasks: s.tasks.filter((t) => t.id !== id && t.parent !== id) } : s));
    void sync.current?.kick(true);
    return true;
  }, [notify]); // eslint-disable-line react-hooks/exhaustive-deps

  const setPriority = useCallback(async (ids: string[], priority: Priority) => {
    const changed = ids.filter((id) => (find(id)?.priority ?? null) !== priority);
    await Promise.all(changed.map((id) => edit(id, { priority }, { priority } as Partial<Task>)));
  }, [edit]); // eslint-disable-line react-hooks/exhaustive-deps

  /** A finished job, again: reopen it (undo its completion) and give it back to Claude. */
  const runAgain = useCallback(async (id: string) => {
    const t = find(id);
    if (!t) return;
    await send(taskOp("edit", id, "Run again", {
      path: `/tasks/${enc(id)}/again`, patch: { ...(t.status === "done" ? undoPatch(t) : {}), assignee: "claude", tags: t.tags.filter((g) => g !== NEEDS_ALEX), status: "open" },
    }));
  }, [send]); // eslint-disable-line react-hooks/exhaustive-deps

  // --- settings writes ----------------------------------------------------------------------
  const saveSettings = useCallback(async (s: Partial<DispatchSettings["settings"]>) => {
    setSettings((cur) => (cur ? { ...cur, settings: { ...cur.settings, ...s } } : cur));
    const r = await write(() => put<DispatchSettings>("/settings", s));
    if (r) setSettings(r);
    else void loadSettings();
  }, [write, loadSettings]);

  const answerQuota = useCallback(async (key: string, verdict: "approve" | "stop") => {
    const r = await write(() => post<unknown>("/quota/answer", { key, verdict }));
    void loadSettings();
    return !!r;
  }, [write, loadSettings]);

  const saveView = useCallback(async (name: string, patch: Partial<Omit<SavedView, "name" | "builtin" | "updated">>) => {
    const r = await write(() => put<ViewsReply>(`/views/${enc(name)}`, patch));
    if (r) { setViews(r.views); storeViews(r.views); }
    return !!r;
  }, [write]);
  const removeView = useCallback(async (name: string) => {
    const r = await write(() => del<ViewsReply>(`/views/${enc(name)}`));
    if (r) { setViews(r.views); storeViews(r.views); }
    return !!r;
  }, [write]);

  // The old per-device sorts move into the views once the records are here (data/views.ts carrySortsOver).
  useEffect(() => {
    if (conn !== "live" || carried.current || !allViews.some((v) => v.builtin)) return;
    carried.current = true;
    void carrySortsOver(allViews, saveView);
  }, [conn, allViews, saveView]);

  const runList = useMemo(() => Object.values(apiRuns), [apiRuns]);
  const today = dayOf(now);
  const runs = useMemo(() => deriveRuns(tasks, runList, settings, today), [tasks, runList, settings, today]);
  runsRef.current = runs;
  const [folders, setFoldersState] = useState<FolderKey[]>([]);
  const setFolders = useCallback((f: FolderKey[]) => setFoldersState((cur) => (JSON.stringify(cur) === JSON.stringify(f) ? cur : f)), []);
  const lists = useMemo(() => deriveLists(tasks, folders), [tasks, folders]);

  const value = useMemo<Store>(() => ({
    now, frozen: FROZEN, conn, readOnly: conn === "login" || (conn !== "live" && !snap?.version),
    online: conn === "live", waiting: queue.length, pending: (id) => queue.some((o) => o.task === id),
    chatOutbox: (id) => ({ first: queue.some((o) => o.kind === "chat" && o.task === id),
      messages: unarrived(queue.filter((o) => o.kind === "reply" && o.task === id), activity[id]?.steps).map((o) => ({ op: o.op, text: String(o.body.text ?? "") })),
      sending: conn === "live",
      stalled: stalledOps(queue.filter((o) => o.task === id), clock, STALLED_AFTER_MS).length > 0,
      failed: queue.find((o) => o.task === id && o.failed)?.failed }),
    rejected, dismissRejected: () => setRejected([]),
    stalled: stalledOps(queue, clock, STALLED_AFTER_MS).length,
    refused: refusedOps(queue).map((o) => ({ op: o.op, task: o.task, label: o.label, error: o.failed ?? "" })),
    retryOutbox, discardRefused,
    snapshotAt: snap?.at ?? null, version: snap?.version ?? null,
    tasks, lists, folders, setFolders, runs, transport, settings, answerQuota, views, pins, allViews, viewsFresh, saveView, removeView, notice, refStates: refRows ?? [], isHiddenRef, setHidden, refStateOf, setRefState,
    activityFor: (id) => activity[id], watchActivity, loadActivity, reply, setModel, stop, markSeen: (id, s) => void markSeen(id, s), markAllSeen,
    task: (id) => tasks.find((t) => t.id === id),
    completionsFor: (id) => details[id],
    artifactsFor: (id) => detailArts[id],
    loadDetail: (id) => void loadDetail(id),
    complete: (id) => void complete(id), undoDone: (id) => void undoDone(id), toggle,
    snooze: (id, u) => void snooze(id, u), unsnooze: (id) => void unsnooze(id),
    edit, archive: (id) => void archive(id), unarchive: (id) => void unarchive(id), move, addSubtask,
    place: (ids, spot) => void place(ids, spot), unorder: (p, l) => void unorder(p, l),
    completeMany: (ids) => void completeMany(ids), snoozeMany: (ids, u) => void snoozeMany(ids, u), moveToDay: (ids, d) => void moveToDay(ids, d), archiveMany: (ids) => void archiveMany(ids), handBack: (id, a) => void handBack(id, a),
    capture: (t, o) => capture(t, o), startChat, releaseChat, eraseChat, keepChat,
    setPriority: (ids, p) => void setPriority(ids, p),
    runAgain: (id) => void runAgain(id),
    saveSettings: (s) => void saveSettings(s),
    refresh: () => void sync.current?.kick(true),
    dismissNotice,
    notify, revertEvent, undoLast,
    lastAction, undoAction, dismissAction, announceAdded,
  }), [lastAction, undoAction, dismissAction, announceAdded, dismissNotice, unarchive, now, conn, queue, rejected, clock, retryOutbox, discardRefused, snap?.at, snap?.version, tasks, lists, folders, setFolders, runs, transport, activity, watchActivity, loadActivity, reply, setModel, stop, markSeen, markAllSeen, settings, views, pins, allViews, viewsFresh, saveView, removeView, notice, refRows, isHiddenRef, setHidden, refStateOf, setRefState, details, detailArts, loadDetail, complete, undoDone, toggle, snooze, unsnooze, edit, archive, moveToDay, move, place, unorder, completeMany, snoozeMany, archiveMany, addSubtask, handBack, capture, runAgain, saveSettings, answerQuota, notify, setPriority, startChat, eraseChat, keepChat, revertEvent, undoLast]);

  return <Ctx.Provider value={value}>{kids}</Ctx.Provider>;
}

/** The "Snooze" choices, as dates. */
export function snoozeChoices(now: string): { key: string; label: string; hint: string; until: string }[] {
  const today = dayOf(now);
  const dow = parse(today).getDay();
  const sat = addDays(today, ((6 - dow + 7) % 7) || 7);
  const mon = addDays(today, ((1 - dow + 7) % 7) || 7);
  return [
    { key: "t", label: "Tomorrow", hint: friendlyDay(addDays(today, 1), now) === "Tomorrow" ? shortDate(addDays(today, 1)) : "", until: addDays(today, 1) },
    { key: "w", label: "This weekend", hint: `Sat ${shortDate(sat)}`, until: sat },
    { key: "n", label: "Next week", hint: `Mon ${shortDate(mon)}`, until: mon },
    { key: "3", label: "In 3 days", hint: `${friendlyDay(addDays(today, 3), now)} ${shortDate(addDays(today, 3))}`, until: addDays(today, 3) },
  ];
}


/** Steps by id, in id order: a rewritten step (a tool's result arrived) replaces the old one. */
export function upsertSteps(have: Step[], add: Step[]): Step[] {
  if (!add.length) return have;
  const byId = new Map(have.map((s) => [s.id, s]));
  for (const s of add) {
    const old = byId.get(s.id);
    if (!old || old.rev <= s.rev) byId.set(s.id, s);
  }
  return [...byId.values()].sort((a, b) => a.id - b.id);
}

/** One of: data (the server answered), queued, cancelled, error. */
type Sent = { data?: ApiTask | null; queued?: true; cancelled?: true; error?: string };

/** A captured line's title and notes until the server's own split arrives (capture.title_and_notes):
 *  the first line, cut at a word near 100 characters; the whole text goes to notes when cut. */
export function titleAndNotes(text: string): { title: string; notes: string } {
  const lines = text.trim().split("\n").map((l) => l.trim()).filter(Boolean);
  let title = lines[0] ?? "";
  if (title.length > 100) title = (title.slice(0, 100).replace(/\s+\S*$/, "") || title.slice(0, 100)).replace(/[ ,.;:-]+$/, "") + "…";
  const full = lines.length === 1 && title === lines[0];
  return { title, notes: full ? "" : text.trim() };
}
