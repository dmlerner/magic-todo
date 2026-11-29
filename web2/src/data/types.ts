// Shapes the v2 UI works with. Task is the server's task (README "Data"), with timestamps turned
// into local "YYYY-MM-DDTHH:MM:SS" strings and `order` = its place in the server's tree order
// (see map.ts). Run (a Claude job) is derived from the task and its latest run record (runs API);
// Step and ApiRun are the runs API's shapes. Pebble* are GET /api/pebble's (magictodo/pebble.py).

export type Priority = "high" | "low" | null;

export type Repeat = { every: string; from: "completion" | "due" };

/** task.capture: where a task typed or said came from (README "Capture"). Saved as typed; tasks
 *  captured before 2026-11-12 may carry the old tidy-up keys (status, summary, ...), unused. */
export type Capture = {
  id: string;
  text: string;
  source: string;
  time: string;
};

export type Task = {
  id: string;
  title: string;
  notes: string;
  parent: string | null;
  list: string | null;
  tags: string[];
  due: string | null; // YYYY-MM-DD or YYYY-MM-DDTHH:MM
  hide_until: string | null;
  repeat: Repeat | null;
  status: "open" | "done";
  created: string;
  completed: string | null;
  archived: string | null; // when; archived tasks are out of every view
  assignee: "claude" | null;
  assignee_cwd: string | null;
  assignee_result: string | null;
  capture: Capture | null;
  /** "high" = Important, "low" = Someday, null = normal (README "Order"). */
  priority: Priority;
  /** Hand order among its siblings (drag and drop); null = by due date. See siblingCmp. */
  position: number | null;
  /** Deliverables filed under this task (its own, not its subtasks'): GET /api/tasks rows. */
  artifacts?: number;
  /** Set on a chat with Claude (docs/chat.md): `about` is the task it was started from. */
  /** files: attachment ids Alex sent with the first message (todo ge9a); hold: they are still uploading. */
  chat?: { about: string | null; quote?: string; ticket?: ChatTicket; view?: ChatView; fork?: string; incognito?: boolean; project?: string; named?: string; keep_min?: number | null; files?: number[]; hold?: boolean; said?: string } | null; // said: when Alex last sent a message in it
  /** Ids of tasks that must be finished first (the server's `blocked_by`; older data lacks it). Use selectors.openBlockers. */
  blocked_by?: string[];
  /** When anything about it last changed (its last event; GET /api/tasks), for the "date modified" sort. */
  modified?: string;
  /** API-equivalent dollars of this task's own Claude runs (GET /api/tasks); lib/sort adds subtasks'. */
  cost_usd?: number;
  /** Minutes someone expects the work to take (PATCH estimate). */
  estimate?: number | null;
  /** When Alex's timer started (local time), or null. */
  started?: string | null;
  /** Hidden with Hide (docs/design-panes.md): out of every list, still open and still running. Set from the server's `hidden: true` and the ref slice. */
  hidden?: boolean;
  order: number;
};

/** One completion from GET /api/tasks/{id} (`completed_on` is the day it counts for). */
export type Completion = { task: string; time: string; on: string; source: string; event: string };

/** A Claude job's state as the UI shows it (Run.status). */
export type RunStatus = "queued" | "running" | "waiting" | "done" | "failed" | "stopped";

/** A step of a Claude run (README "The runs API"): stored as it happens, pushed by /api/events.
 *  `time` is local wall-clock (map.ts). A `tool` step is sent again with the same id and a new
 *  `rev` when its result arrives, so steps are upserted by id. */
export type StepKind = "start" | "text" | "thinking" | "tool" | "result" | "error" | "message"; // thinking: a summary of Claude's reasoning
export type Step = {
  id: number;
  rev: number;
  task: string;
  run: string;
  turn: number; // 0 = the job, n = Alex's n-th reply
  time: string;
  kind: StepKind;
  summary: string;
  data: {
    text?: string; final?: boolean; sub?: string; // text, thinking
    tool?: string; input?: string; file?: string; ok?: boolean; output?: string; // tool
    status?: string; cost_usd?: number | null; duration_ms?: number | null; turns?: number | null; error?: string | null; // result, error
    from?: string; reply?: string; files?: number[]; // message (files: attachment ids sent with it, todo ge9a)
    op?: string; // message: the outbox id it was sent with (X-Todo-Op), so its queued copy is dropped (todo mbag)
    attempt?: number; model?: string | null; cwd?: string; // start
    after_review?: number; // start: the turn a review sent back (its round), "Continuing after review"
    review?: Review; // text: the coordinator's verdict on the run, not Claude's words (lib/review.ts)
    [k: string]: unknown;
  };
};

/** One coordinator review of a finished run (magictodo/dispatch.py Tasks.review, MTD-hw6kd1). */
export type Review = {
  verdict: "accept" | "send_back" | "follow_up" | "alex";
  reason?: string; message?: string; shadow?: boolean; round?: number; model?: string | null; cost?: number | null;
  error?: string | null; handback?: boolean; at?: string;
};

export type RunFile = { path: string; rel: string | null; size: number; modified: string };

/** A deliverable the Claude session reported (ARTIFACT: line; server artifacts.py): a file under life/ or a URL. */
export type Artifact = {
  id: number; run: string; kind: "file" | "url"; label: string; time: string; url: string; path?: string; mime: string | null; size: number | null; missing?: boolean;
  /** The (sub)task it is filed under, and that task's title when it came from a subtask's run. */
  task: string; task_title?: string;
  /** Its Google Drive page (opens the Drive app on the phone), or the server link that finds it; null for a plain URL. */
  drive: string | null;
  /** A file Alex attached (a photo, recording or any file; server attachments.py), not a Claude deliverable. */
  attached?: boolean;
};

export type RunReply = { id: string; text: string; time: string; status: "queued" | "running" | "done" | "failed" | "stopped"; started: string | null; finished: string | null; error: string | null };

/** A run record from the runs API: one per task cycle (`<task>@<completion or new>`). */
export type ApiRun = {
  key: string;
  task: string;
  title: string;
  status: "running" | "finishing" | "done" | "handed_back" | "failed" | "interrupted" | "stopped";
  attempts: number;
  started: string | null;
  starts: string[];
  finished: string | null;
  session_id: string | null;
  model: string | null;
  cwd: string | null;
  steps: number;
  last_step: Step | null;
  result: string | null;
  error: string | null;
  cost_usd: number | null;
  seen: string | null; // when Alex saw this finished run (server side: the phone, widget and watch agree)
  outcome?: string | null; // "yours": Claude filed a watch capture back to Alex
  replying: boolean;
  replies: RunReply[];
  files?: RunFile[]; // only from /activity
};

/** GET /api/tasks/{id}/activity, kept per task while it is on screen. */
export type Activity = {
  task: string;
  runs: ApiRun[];
  steps: Step[];
  artifacts: Artifact[];
  can_reply: boolean;
  at: number; // when it was loaded (ms)
};

/** A Claude job as the UI shows it: the task plus its latest run (selectors.deriveRuns). */
export type Run = {
  id: string;
  task: string;
  top: boolean; // a top-level task: only these get a row in Finished
  chat: boolean; // a chat with Claude: not a job, left out of the Claude lists
  status: RunStatus;
  run: ApiRun | null; // the latest run record, if it ever ran
  started: string | null;
  finished: string | null;
  model: string;
  cwd: string;
  attempt: number;
  cost_usd: number | null;
  session: string;
  last: Step | null; // the newest step (the "Running" line)
  question?: string; // when status is waiting: what Claude needs from Alex
  reply?: RunReply; // Alex's reply that is queued or being answered
  retrying?: boolean; // queued again after a failed or interrupted attempt
  starts?: string; // queued but held until this later day (its own or an ancestor's hide_until)
  hidden?: boolean; // hidden with Hide, or under a task that is: out of the Claude lists (it still runs)
};

export type PebbleStatus = "open" | "in_progress" | "blocked";

export type PebbleTicket = {
  id: string;
  title: string;
  status: PebbleStatus;
  priority: number | null;
  type: string;
  description: string;
  comments: { text: string; time: string | null }[];
  created: string | null;
  updated: string | null;
  status_changed: string | null;
  parent: string | null;
  blocked_by: string[]; // its blockers that are still open
  ask: boolean; // blocked, titled "Ask Alex..."
  recommended: string | null; // the one-tap answer, from "Recommended default: ..."
};

export type PebbleProject = {
  key: string; // the folder's name (parent-name when two share one); the API's {project}
  name: string;
  path: string;
  rel: string; // under life/
  hidden: boolean;
  found: boolean; // by the scan (else added by hand)
  extra: boolean; // added by hand in Settings
  error: string | null;
  write_error?: { text: string; time: string } | null; // a background answer write that failed (magictodo/pebble.py)
  read_at: string | null;
  loaded: boolean;
  counts: { open: number; in_progress: number; blocked: number; asks: number };
  tickets: PebbleTicket[];
};

/** GET /api/pebble */
export type PebbleView = {
  root: string;
  scanned_at: string | null;
  checked_at: string | null;
  refreshing: boolean;
  loading: boolean;
  settings: { extra: string[]; hidden: string[] };
  projects: PebbleProject[];
  /** Scratch folder id -> the project its run was billed to (metrics.db billed_projects; todo bj8h). */
  billed?: Record<string, string>;
};

/** An Ask Alex ticket in "Waiting on you". `answered`: what Alex answered from this device
 *  (it stays on screen, answered, with Undo, until he moves on). */
/** A chat's Pebble ticket (POST /api/chats `ticket`, chat.check_ticket): project is its folder. */
export type ChatTicket = { project: string; id: string; title?: string };
/** A chat about a list (UI 15b): the view's name, its filter and the ids it showed (chat.py check_view). */
export type ChatView = { name: string; query: string; ids: string[] };

export type PebbleAsk = PebbleTicket & { project: PebbleProject; answered?: string };

export type ListDef = { id: string; name: string; folder?: string | null }; // folder: a list that is a project (UI 20)

/** A row of GET /api/history: one event, with a one-line text ("Done · Clean toilets"). */
export type HistoryRow = { id: string; time: string; source: string; op: string; task: string | null; title: string; text: string;
  /** The verb (src/verbs.ts id) the change was; History names its button by the inverse. `by`: me or claude. */
  verb?: string; by?: "me" | "claude"; undoable: boolean; undone: boolean;
  /** The long text the change carries (a note added, a result written; server history.detail), folded as a gist line. */
  detail?: string };

/** GET /api/settings */
export type DispatchSettings = {
  settings: {
    max_parallel: number; max_attempts: number; model: string | null;
    coord_review?: "on" | "shadow" | "off"; // the coordinator reviews done runs (MTD-hw6kd1); absent on an older server
    coord_intake?: "size" | "split" | "off"; // sizes new Claude tasks; split (set by hand) also splits them
    task_model?: "auto" | "default"; // Sonnet or Opus per task, chats on Sonnet (todo 6fn9); absent on an older server
    coord_followup?: "on" | "off"; // follow-through on answered Ask Alex tickets (MTD-zp8btv, MTD-t7svgo)
    show_chores?: "on" | "off"; // show #chore tasks in the lists (todo k030); off or absent: hidden
    show_subtasks?: "on" | "off"; // show subtasks in the lists (todo 49fc); on or absent: shown
  };
  limits: Record<string, (number | string | null)[]>; // [min, max] for numbers; the choices for model
  running: { task: string; title: string; started: string }[];
  waiting?: Record<string, string>; // task id -> why its queued job (or reply) has not started (dispatch.wait_reasons)
  launches_today: number;
  pace?: Pace;
  usage?: Usage;
  quota?: Quota;
};

/** The quota owner (magictodo/quota.py, docs/quota.md): the 90% reserve and runaway pauses. */
export type QuotaTrip = {
  key: string; task?: string; job?: string; title: string | null; usd: number; why: string;
  status: "pending" | "approved" | "stopped"; asked: string; answered?: string; approved_usd?: number;
};
export type Quota = {
  hold: string | null; reserve_pct: number;
  week: { used_pct: number | null; resets: string | null; stale: boolean };
  rules: { task_usd: number; burn_usd: number; burn_h: number; job_usd: number; pct_per_usd: number; task_pct: number; job_pct: number };
  trips: QuotaTrip[];
  top_tasks: { task: string; title: string | null; usd: number; burn_usd: number }[];
  top_jobs: { job: string; usd_24h: number }[];
  pace_hint: string | null;
};

/** The Claude plan's weekly usage (magictodo/usage.py). Times are local, no offset. */
export type UsageStatus = "ok" | "close" | "over" | "blocked" | "unknown";
export type Usage = {
  status: UsageStatus; used_pct: number | null; projected_pct: number | null; runs_out: string | null;
  resets: string; elapsed_pct: number; at: string | null; age_min: number | null; stale: boolean; source: "live" | "hourly" | null;
  five_hour: { used_pct: number; resets: string | null; projected_pct: number | null; runs_out: string | null; status: UsageStatus } | null;
  app: { pct: number | null; usd: number; calls: number; by_project: { project: string; calls: number; usd: number; pct: number | null }[] } | null;
  /** The subscription, read live from the account (usage.plan): "Max 20x", 200 ($ a month; null if unknown).
   *  source "login" = the live read failed and this is the last login's (may be out of date). */
  plan?: { name: string; usd_month: number | null; label?: string | null; source?: "live" | "login"; checked?: string | null; stale?: boolean } | null;
  /** This week's used % over time (usage.history, todo vffj): [hours since `start`, used %], the last reading
   *  each half hour. Only in GET /api/settings and /api/usage. */
  history?: { start: string; points: [number, number][] } | null;
};

/** Weekly quota pace (magictodo/pace.py), display only: nothing waits on it (todo 9f01). */
export type Pace = {
  enabled: boolean; ahead: boolean; used_pct: number | null; elapsed_pct: number; margin_pts: number;
  resets: string; clears: string | null; reason: string; source_age_min: number | null;
};
