// "Chat about it" beside Send on every box Alex answers Claude in (todo 8fgc, docs/chat.md "From a reply
// box"): a job's reply and answer boxes, the Waiting cards, Tell Claude, and an Ask Alex ticket's answer.
// What is typed becomes the chat's first message and the chat opens at once; with nothing typed it opens
// the new-chat screen about the task or ticket. The server forks a waiting job's own session for it, so
// the chat knows everything the job did, and Claude sends the answer back when Alex says so.
import { useCallback, useEffect, useRef } from "react";
import { useStore } from "@/data/store";
import type { ChatView, PebbleAsk } from "@/data/types";
import type { ListCtx } from "@/lib/advance";
import { go } from "@/lib/router";

export type ChatTarget = { about: string } | { ask: PebbleAsk };

/** `#/chat?ticket=` names a ticket as `<project key>:<ticket id>`. */
export const ticketParam = (a: PebbleAsk) => `${a.project.key}:${a.id}`;

export function useChatAbout(target: ChatTarget): (text: string) => Promise<boolean> {
  const { startChat } = useStore();
  const about = "about" in target ? target.about : null;
  const ask = "ask" in target ? target.ask : null;
  return useCallback(async (text: string) => {
    if (!text.trim()) {
      go("chat", null, ask ? { ticket: ticketParam(ask) } : { about: about! });
      return true;
    }
    const id = await startChat(text, ask ? { ticket: { project: ask.project.path, id: ask.id, title: ask.title } } : { about });
    if (!id) return false;
    go("claude", id);
    return true;
  }, [startChat, about, ask]);
}

// --- Chat about this, on anything (UI 15b, docs/design-skimmable-output.md 2.3) -----------------------------
// One target for every place it is given: a task (any row kind drawn as a task: a chore, a Claude task, a chat),
// a Pebble ticket or question ("<project key>:<id>"), or the list on screen (a view: name, filter, ids shown).
// A text selection inside an item's frame adds the selected text as the quote.

/** The chat's `quote` is capped at chat.py QUOTE_MAX. */
const QUOTE_MAX = 4000;

export type ChatOn = { about?: string; ticket?: string; view?: ChatView; quote?: string | null };

/** The new-chat screen's address for `on` (screens/Chat.tsx reads the same params). */
export function chatParams(on: ChatOn): Record<string, string> {
  const p: Record<string, string> = {};
  if (on.about) p.about = on.about;
  else if (on.ticket) p.ticket = on.ticket;
  else if (on.view) Object.assign(p, { view: on.view.name, vq: on.view.query, vids: on.view.ids.join(",") });
  const q = on.quote?.trim();
  if (q) p.quote = q.slice(0, QUOTE_MAX);
  return p;
}

/** Open the new-chat screen about `on`; what Alex types there is the chat's first message. */
export function chatAboutThis(on: ChatOn) {
  go("chat", null, chatParams(on));
}

// --- Chat in place (docs/design-panes.md 7, F10) ----------------------------------------------------------------
// A task's page and a ticket's pane chat inline: each one on screen registers here, and a "Chat about this" (the
// selection button, Shift+C, a ticket's Chat button) for it turns its composer's chat mode on, with the selected
// text as the quote, instead of leaving for the new-chat screen. Nothing on screen takes it (a list, an archived
// task, read-only): the new-chat screen, as before.

/** Takes `on` into its own chat mode and returns true, or returns false when `on` isn't its item. */
type InPlace = (on: ChatOn) => boolean;
const inPlace = new Set<InPlace>();

/** Register the item on screen as an in-place chat target (TaskPage, TicketPane). */
export function useChatInPlace(take: InPlace) {
  const ref = useRef(take);
  ref.current = take;
  useEffect(() => {
    const h: InPlace = (on) => ref.current(on);
    inPlace.add(h);
    return () => { inPlace.delete(h); };
  }, []);
}

/** Chat about `on`: in place when its item is on screen and takes it, else on the new-chat screen. */
export function chatHere(on: ChatOn) {
  for (const h of [...inPlace].reverse()) if (h(on)) return;
  chatAboutThis(on);
}

/** `?view=&vq=&vids=` back into a ChatView (null when the address has none). */
export function viewParam(params: URLSearchParams): ChatView | null {
  const name = params.get("view");
  if (name === null) return null;
  return { name, query: params.get("vq") ?? "", ids: (params.get("vids") ?? "").split(",").filter(Boolean) };
}

/** The list on screen as a chat target: its title, filter and every id it shows, in order (ui.listCtx, set by
 *  the list screens). Null off a list. */
export function listOnScreen(ctx: ListCtx | null, screen: string): ChatView | null {
  if (!ctx || ctx.screen !== screen || screen === "chat") return null;
  return { name: ctx.title, query: ctx.query ?? "", ids: ctx.sections.flatMap((s) => s.ids).filter((id) => !id.includes(":")) };
}

/** The frame a node is in, as a chat target: the open task's page or a ticket's pane (data-chat-about /
 *  data-chat-ticket on their roots). */
export function frameTarget(node: Node | null): ChatOn | null {
  const el = node instanceof Element ? node : node?.parentElement;
  const f = el?.closest<HTMLElement>("[data-chat-about], [data-chat-ticket]");
  if (!f) return null;
  return f.dataset.chatAbout ? { about: f.dataset.chatAbout } : { ticket: f.dataset.chatTicket! };
}

/** The selected text and its frame, when the selection is non-empty and lies inside one frame. */
export function selectionInFrame(): { on: ChatOn; text: string } | null {
  const sel = typeof window === "undefined" ? null : window.getSelection();
  if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
  const range = sel.getRangeAt(0);
  // Chromium's mobile emulation can give "" from the selection while its range holds the text.
  const text = (sel.toString() || range.toString()).trim();
  if (!text) return null;
  const on = frameTarget(range.commonAncestorContainer);
  if (!on) return null;
  const el = range.commonAncestorContainer instanceof Element ? range.commonAncestorContainer : range.commonAncestorContainer.parentElement;
  if (el?.closest("input, textarea, [contenteditable]")) return null;   // editing, not quoting
  return { on, text };
}
