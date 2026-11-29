// Task ids and Pebble ticket ids in text become links (todo qx02): "I've updated job d0qv" opens task d0qv,
// "MTD-akk44u" opens that ticket. Used by components/Markdown.tsx as a remark plugin, so it reaches every
// note, chat message, Claude result, run step and ticket the app renders as Markdown.
//
// Only ids that exist are linked (the store's tasks, the Pebble view's tickets and project prefixes), never a
// word that merely has the shape. A task id is 4 characters of model.ID_ALPHABET; one made of letters only
// ("fkff", but also a word like "that" if such a task existed) is linked only right after a word that says it
// is one ("task", "job", "todo", "subtask", "chat", "parent", "id"), or a run of them ("jobs fkff and gm9r"),
// or when it is alone in `code`. Ids with a digit ("d0qv", "k6q2") need no such word.
// A link's address is the item's permalink (`#/i/task/d0qv`, docs/design-panes.md 5, F9), so Copy link address and a
// new tab get the stable form; a plain click still opens it beside what is on screen (Markdown.tsx's openRef).
// Pure (no React, no DOM), so node's test runner can load it: web2/tests/refs.test.ts.
import { refPath } from "./pane.ts";

export type RefIndex = {
  /** A task with this id is in the store. */
  task: (id: string) => boolean;
  /** The ticket pane's value ("<project key>:<id>") for a Pebble ticket id, or null when no project has it. */
  ticket: (id: string) => string | null;
};

export type Ref = { kind: "task"; id: string } | { kind: "ticket"; id: string; value: string };
export type Piece = string | (Ref & { text: string });

const ID = "[0-9abcdefghjkmnpqrstvwxyz]{4}";
const TICKET = "[A-Z][A-Z0-9]{1,9}-[0-9a-z]{4,8}";
const TOKEN = new RegExp(`(?<![\\w./-])(?:(${TICKET})|(${ID}))(?![\\w/-])`, "g"); // not inside a word, path or file name
const ONLY_TASK = new RegExp(`^${ID}$`);
const ONLY_TICKET = new RegExp(`^${TICKET}$`);
/** A word just before a letters-only id that says it is a task id ("job fkff", "todo task (fkff", "id: fkff"). */
const CONTEXT = /\b(?:tasks?|jobs?|todos?|subtasks?|chats?|parent|ids?)\b[\s:#(,'"`*_]*$/i;
/** What may sit between two ids of one run ("fkff, gm9r and wynt"). */
const BETWEEN = /^(?:\s*(?:,|;|\/|&|\+|\band\b|\bor\b)\s*|\s+)$/i;

/** The ref an exact token stands for, if any (`ctx`: a word before it said it is a task). */
function resolve(token: string, ctx: boolean, ix: RefIndex): Ref | null {
  if (ONLY_TICKET.test(token)) {
    const value = ix.ticket(token);
    return value ? { kind: "ticket", id: token, value } : null;
  }
  if (!ONLY_TASK.test(token) || !ix.task(token)) return null;
  return ctx || /\d/.test(token) ? { kind: "task", id: token } : null;
}

/** `text` cut into plain strings and refs, in order. Returns [text] when it has none. */
export function splitRefs(text: string, ix: RefIndex): Piece[] {
  const out: Piece[] = [];
  let last = 0;
  let prevRef = false; // the previous token was linked as a task in a run that had its context word
  for (const m of text.matchAll(TOKEN)) {
    const at = m.index!;
    const between = text.slice(last, at);
    const ctx: boolean = CONTEXT.test(text.slice(Math.max(0, at - 40), at)) || (prevRef && BETWEEN.test(between));
    const ref = resolve(m[0], ctx, ix);
    if (!ref) { prevRef = false; continue; }
    if (between) out.push(between);
    out.push({ ...ref, text: m[0] });
    last = at + m[0].length;
    prevRef = ref.kind === "task" && (ctx || prevRef);
  }
  if (!out.length) return [text];
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** An inline-code span that is exactly one id: `d0qv`, `MTD-akk44u`. Letters-only task ids count here. */
export function codeRef(code: string, ix: RefIndex): Ref | null {
  return resolve(code.trim(), true, ix);
}

// The mdast nodes this touches, typed loosely (no @types/mdast dependency).
type Node = { type: string; value?: string; children?: Node[]; data?: Record<string, unknown>; url?: string; title?: null };
const SKIP = new Set(["link", "linkReference", "definition", "code", "html", "math", "inlineMath", "image", "imageReference"]);

/** The pane ref ("task:d0qv", "ticket:<project key>:<id>") an id in text stands for. */
export const paneRefOf = (ref: Ref): { kind: "task" | "ticket"; id: string } =>
  ref.kind === "task" ? { kind: "task", id: ref.id } : { kind: "ticket", id: ref.value };

const refLink = (ref: Ref, children: Node[]): Node => {
  const p = paneRefOf(ref);
  return {
    type: "link",
    url: `#${refPath(p)}`,
    title: null,
    // Becomes the `data-ref` attribute; Markdown's `a` renders such links as in-app ones. skipHtml means
    // text itself can't make an <a data-ref>.
    data: { hProperties: { dataRef: `${p.kind}:${p.id}` } },
    children,
  };
};

function walk(node: Node, ix: RefIndex): void {
  const kids = node.children;
  if (!kids) return;
  const next: Node[] = [];
  for (const k of kids) {
    if (k.type === "text" && k.value) {
      for (const p of splitRefs(k.value, ix)) next.push(typeof p === "string" ? { type: "text", value: p } : refLink(p, [{ type: "text", value: p.text }]));
    } else if (k.type === "inlineCode" && k.value) {
      const ref = codeRef(k.value, ix);
      next.push(ref ? refLink(ref, [k]) : k);
    } else {
      if (!SKIP.has(k.type)) walk(k, ix);
      next.push(k);
    }
  }
  node.children = next;
}

/** The remark plugin: `remarkPlugins={[[remarkRefs, index]]}`. */
export function remarkRefs(ix: RefIndex) {
  return (tree: Node) => walk(tree, ix);
}

type TicketLike = { id: string };
type ProjectLike = { key: string; tickets: TicketLike[] };

/** Ticket ids and prefixes of the Pebble view: an id it lists opens there; another id with a prefix only one
 *  project uses (a closed ticket, say) opens that project's pane, which says it isn't open any more. */
export function ticketIndex(projects: ProjectLike[]): (id: string) => string | null {
  const byId = new Map<string, string>();
  const byPrefix = new Map<string, string | null>();
  const add = (key: string, id: string) => {
    byId.set(id, key);
    const pre = id.slice(0, id.lastIndexOf("-"));
    const had = byPrefix.get(pre);
    byPrefix.set(pre, had === undefined || had === key ? key : null); // null: two projects use it
  };
  for (const p of projects) for (const t of p.tickets) add(p.key, t.id);
  return (id) => {
    const key = byId.get(id) ?? byPrefix.get(id.slice(0, id.lastIndexOf("-"))) ?? null;
    return key ? `${key}:${id}` : null;
  };
}
