// What the one composer under an item's page does (docs/design-ground-up-ui.md 4.4, item 4): its
// placeholder says what sending does. Pure, so the table test (web2/tests/composer.test.ts) can read it.
//
//   reply      continues Claude's session (store.reply, POST /reply): needs the server
//   handBack   goes into the notes as "[date Alex] ..." and the task goes to Claude (store.handBack,
//              a queued write: works offline)
//   a chat     continues the chat's session (store.reply), and waits in the outbox while offline (todo xs4j)
//   a ticket   a Question ticket's reply goes to its Pebble (usePebble().answer): "Reply…" (4.8)
import type { Run } from "@/data/types";

export type ComposerMode = "needs" | "running" | "replied" | "follow-up" | "reply" | "more" | "tell" | "chat" | "answer";

export type Composer = {
  mode: ComposerMode;
  via: "reply" | "handBack";
  placeholder: string;
  /** The box's accessible name. */
  label: string;
  /** Under the box on wider screens. */
  footer: string;
  /** Needs you: the bar has the Needs you tone. */
  needs: boolean;
  /** Sending works offline (it waits in a queue). */
  offlineOk: boolean;
};

const TELL = "Goes into the notes, and Claude gets the task (with any files you attach).";

/** A chat's composer: "Message…". It takes a message at any time (todo szs8), even before Claude has
 *  started the chat: the server queues it and Claude answers it after its first turn. Offline it waits in
 *  the outbox (todo xs4j), behind the chat itself when that was made offline too, except in an incognito
 *  chat (nothing is kept on the device). null (say why: `chatHint`): read-only, offline incognito, or a chat
 *  whose session can't go on (`canReply` false: no longer Claude's). */
export function chatComposer(run: Run | undefined, o: { online: boolean; readOnly: boolean; canReply?: boolean; incognito: boolean }): Composer | null {
  if (o.readOnly) return null;
  const ok = o.online ? o.canReply !== false : !o.incognito;
  const footer = run?.session ? "Continues the same chat" : "Claude answers it after its first reply";
  return ok ? { mode: "chat", via: "reply", placeholder: "Message…", label: "Reply", footer, needs: false, offlineOk: true } : null;
}

export const chatHint = (o: { online: boolean; incognito: boolean }) =>
  !o.online && o.incognito ? "Offline: reconnect to keep chatting." : "";

/** An Ask Alex ticket's answer box (4.8): the recommended answer sits above it as one tap. */
export const answerComposer = (id: string): Composer =>
  ({ mode: "answer", via: "reply", placeholder: "Reply…", label: `Reply ${id}`, footer: "A comment in the project's Pebble; the ticket reopens for its next task.", needs: true, offlineOk: false });

/** null: no composer (offline with a session to continue, a session that can't be continued, or read-only). */
export function composerFor(run: Run | undefined, o: { online: boolean; readOnly: boolean; canReply?: boolean }): Composer | null {
  if (o.readOnly) return null;
  const c = (mode: ComposerMode, via: Composer["via"], placeholder: string, label: string, footer: string): Composer =>
    ({ mode, via, placeholder, label, footer, needs: mode === "needs", offlineOk: via === "handBack" });
  if (!run) return c("tell", "handBack", "Say what Claude should do…", "Reply", TELL);
  if (run.status === "waiting") {
    if (!run.session) return c("needs", "handBack", "Reply to Claude…", "Reply", "Goes into the notes, and Claude starts the task again with it.");
    return o.online ? c("needs", "reply", "Reply to Claude…", "Reply", "Claude picks the task back up.") : null;
  }
  if (!run.session) return c("more", "handBack", "Add to what you asked…", "Reply", "Goes into the notes; Claude reads it when it starts.");
  // An archived task keeps it too: a follow-up brings the task back (todo epgv).
  if (!o.online || o.canReply === false) return null;
  const same = "Continues the same task";
  if (run.status === "running") return c("running", "reply", "Reply while it works…", "Reply", `${same}; Claude reads it when this turn ends.`);
  if (run.reply) return c("replied", "reply", "Add to your reply…", "Reply", same);
  if (run.status === "done") return c("follow-up", "reply", "Reply…", "Reply", `${same}: Claude carries on with the same work.`);
  return c("reply", "reply", "Reply to Claude…", "Reply", same);
}

/** How long after Alex last spoke in a task's chat its page still opens talking to that chat (todo jxsx). */
export const CHAT_STICKY_MS = 30 * 60_000;

/** Whether a task's page opens with its composer in chat mode (todo jxsx). Chat mode used to end whenever the page
 *  was left or re-drawn, and the box then quietly sent to the task's own job while the chat was still the last thing
 *  on screen, so Alex's next messages went somewhere he wasn't looking. Now what he last chose on this page in this
 *  app session wins (`stored`: the Chat button, "x", "Chat instead"); with nothing stored the page opens in chat mode
 *  when he spoke in its newest chat (`chatSaid`) in the last CHAT_STICKY_MS and after his last reply to the task's
 *  job (`taskReplied`, the run's queued reply). Times are ISO strings; a bad one counts as never. */
export function chatModeAtOpen(stored: boolean | undefined, chatSaid: string | null | undefined, taskReplied: string | null | undefined, now: number): boolean {
  if (stored !== undefined) return stored;
  const said = chatSaid ? Date.parse(chatSaid) : NaN;
  if (!Number.isFinite(said) || now - said > CHAT_STICKY_MS) return false;
  const replied = taskReplied ? Date.parse(taskReplied) : NaN;
  return !(Number.isFinite(replied) && replied > said);
}
