// The box Alex answers Claude in: on a job's page (pinned to the bottom, "continues the same
// session"), in a "Claude needs you" card, and on the Claude tab's Waiting cards. Enter sends,
// Shift+Enter is a new line; it grows to a few lines. `onChat` adds a chat button beside Send (todo 8fgc).
import { ArrowUp, Check, MessageCircle } from "lucide-react";
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useStore } from "@/data/store";
import { cn } from "@/lib/utils";
import { echoGuard } from "@/lib/imeEcho";
import { holdScroll } from "@/lib/autogrow";

export function ReplyBox({ onSend, onChat, placeholder, label = "Reply", footer, suggestion, autoFocus, className, variant = "inline", offlineOk, above, tools, ready, onPasteFiles, initial }: {
  onSend: (text: string) => Promise<boolean> | void;
  /** Talk it through in a chat instead (components/ChatAbout.tsx): gets what is typed ("" opens the
   *  new-chat screen); false gives the words back. A chat can start offline, so it is not tied to `online`. */
  onChat?: (text: string) => Promise<boolean>;
  placeholder: string;
  label?: string;
  footer?: ReactNode;
  suggestion?: string;
  autoFocus?: boolean;
  className?: string;
  variant?: "inline" | "pinned";
  /** The message is a queued write, not a session reply: it can be sent offline. */
  offlineOk?: boolean;
  /** Above the box (a chat's staged files). */
  above?: ReactNode;
  /** Buttons in a row under the text, left of Send (a chat's attach buttons). Given at all (even
   *  false, when files can't be taken just now): the text gets the box's full width. */
  tools?: ReactNode;
  /** Sendable with no words (files are staged): onSend gets "". */
  ready?: boolean;
  /** Files pasted into the box (a screenshot): taken instead of pasted as text. */
  onPasteFiles?: (files: File[]) => void;
  /** Text already in the box when it opens (d/chat/<text>, todo hjee); not sent until Send. */
  initial?: string;
}) {
  const { readOnly: noWrites, online } = useStore();
  const readOnly = noWrites || (!online && !offlineOk); // a reply continues a Claude session: it needs the server
  const [v, setV] = useState(initial ?? "");
  const [busy, setBusy] = useState(false);
  const ref = useRef<HTMLTextAreaElement>(null);
  const [echo] = useState(echoGuard);   // the keyboard re-adding the last dictated phrase after Send (todo qnrg)
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    holdScroll(el, () => {
      el.style.height = "0px";
      el.style.height = Math.min(el.scrollHeight, 168) + "px";
    });
  }, [v]);
  // `fromBox`: text is what is in the box (Enter passes the textarea's own value, which can be newer than
  // `v` when a key lands before React re-renders); false for the suggested answer.
  const send = async (text: string, fromBox = true) => {
    const t = text.trim();
    if ((!t && !ready) || busy || readOnly) return;
    setBusy(true);
    setV("");
    if (fromBox) echo.sent(text);
    try {
      const ok = await onSend(t);
      if (ok === false && fromBox) { echo.cancel(); setV(text); } // not sent: give the words back
    } finally {
      setBusy(false);
    }
  };
  // With tools (a chat's attach buttons) the text takes the box's whole width and a slim row under
  // it holds the tools on the left and a small Send on the right, as in the Claude app (todo rrfw).
  const stacked = tools !== undefined;
  const chat = async () => {
    if (!onChat || busy || noWrites) return;
    const text = ref.current?.value ?? v;
    setBusy(true);
    setV("");
    echo.sent(text);
    try {
      if (await onChat(text.trim()) === false) { echo.cancel(); setV(text); }
    } finally {
      setBusy(false);
    }
  };
  const chatButton = (shape: string) => onChat && (
    <button type="button" onClick={(e) => { e.stopPropagation(); void chat(); }} disabled={busy || noWrites} data-write
      aria-label="Chat about it instead" title={v.trim() ? "Start a chat with this message" : "Talk it through in a chat"} data-testid="reply-chat"
      className={cn("grid shrink-0 place-items-center text-fg-3 transition-colors hover:bg-white/[0.06] hover:text-fg disabled:text-fg-4", shape)}>
      <MessageCircle className="size-[18px]" />
    </button>
  );
  const sendButton = (shape: string) => (
    <button type="submit" disabled={(!v.trim() && !ready) || busy || readOnly} aria-label="Send" data-write
      className={cn("grid shrink-0 place-items-center bg-accent text-accent-ink transition-colors disabled:bg-well disabled:text-fg-4", shape)}>
      <ArrowUp className="size-[18px]" strokeWidth={2.5} />
    </button>
  );
  return (
    <div className={cn("grid gap-1.5", className)} data-testid="reply-box">
      {above}
      {suggestion && (
        <button type="button" onClick={() => void send(suggestion, false)} className="flex min-h-10 items-center gap-2 rounded-lg border border-dashed border-line-strong px-3 py-2 text-left text-[13.5px] text-fg-2 hover:border-fg-4 hover:text-fg">
          <Check className="size-4 shrink-0 text-fg-3" /><span><span className="text-fg-3">Use the recommended reply:</span> {suggestion}</span>
        </button>
      )}
      <form onSubmit={(e) => { e.preventDefault(); void send(v); }}
        className={cn("border border-line-strong bg-canvas transition-colors focus-within:border-fg-4",
          stacked ? "grid p-1 pt-0" : "flex items-end gap-2 p-1 pl-3.5",
          variant === "pinned" ? "rounded-2xl bg-overlay shadow-[0_-12px_40px_-12px_rgba(0,0,0,1)]" : "rounded-xl")}>
        <textarea ref={ref} value={v} rows={1} autoFocus={autoFocus} disabled={readOnly} aria-label={label}
          onChange={(e) => { if (!echo.isEcho(v, e.target.value)) setV(e.target.value); }} onClick={(e) => e.stopPropagation()}
          onPaste={onPasteFiles && ((e) => { const f = Array.from(e.clipboardData.files); if (f.length) { e.preventDefault(); onPasteFiles(f); } })}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(e.currentTarget.value); } }}
          placeholder={placeholder} data-write
          className={cn("min-h-[40px] resize-none bg-transparent py-[10px] text-[15px] leading-[20px] text-fg outline-none placeholder:text-fg-3", stacked ? "w-full px-2.5" : "flex-1")} />
        {stacked ? (
          <div className="flex items-center gap-1" data-testid="reply-toolbar">
            {tools}
            <span className="flex-1" />
            {chatButton("size-9 rounded-full")}
            {sendButton("size-9 rounded-full")}
          </div>
        ) : <>{chatButton("size-10 rounded-xl")}{sendButton("size-10 rounded-xl")}</>}
      </form>
      {footer && <div className="px-1 text-[12px] text-fg-3">{footer}</div>}
    </div>
  );
}
