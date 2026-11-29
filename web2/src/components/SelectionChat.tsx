// "Chat about this" on selected text (UI 15b, docs/design-skimmable-output.md 2.3): selecting text anywhere in an
// item's frame (a task's page, a Claude task, a chat, a ticket or question) shows one button beside the
// selection; it turns on the item's inline chat with the text as the quote (docs/design-panes.md F10; the new-chat
// screen when the item can't chat in place). `Shift+C` does the same from the
// keyboard (keyboard.ts). Not in edit boxes: there a selection is for editing.
import { MessageCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { chatHere, selectionInFrame, type ChatOn } from "@/components/ChatAbout";

type At = { on: ChatOn; text: string; x: number; y: number };

const W = 168, H = 36, GAP = 8;

function place(): At | null {
  const picked = selectionInFrame();
  if (!picked) return null;
  const r = window.getSelection()!.getRangeAt(0).getBoundingClientRect();
  if (!r.width && !r.height) return null;
  // Below the selection (a phone's own copy bar sits above it, and its handles just under it), above when
  // there is no room below.
  const touch = window.matchMedia?.("(pointer: coarse)").matches;
  const below = r.bottom + (touch ? 30 : GAP);
  const y = below + H < window.innerHeight - 8 ? below : Math.max(8, r.top - H - GAP);
  const x = Math.min(Math.max(8, r.left), window.innerWidth - W - 8);   // under where the selection starts
  return { ...picked, x, y };
}

export function SelectionChat() {
  const [at, setAt] = useState<At | null>(null);
  const pressing = useRef(false);   // a tap may clear the selection before its click: keep the button until then
  useEffect(() => {
    let t = 0;
    const update = () => { window.clearTimeout(t); t = window.setTimeout(() => { if (!pressing.current) setAt(place()); }, 120); };
    document.addEventListener("selectionchange", update);
    window.addEventListener("scroll", update, true);
    window.addEventListener("hashchange", update);
    return () => {
      window.clearTimeout(t);
      document.removeEventListener("selectionchange", update);
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("hashchange", update);
    };
  }, []);
  if (!at) return null;
  return createPortal(
    <button type="button" data-testid="selection-chat" style={{ left: at.x, top: at.y, width: W, height: H }}
      // keep the selection while pressing (a mousedown would clear it before the click)
      onMouseDown={(e) => e.preventDefault()} onPointerDown={() => { pressing.current = true; }}
      onPointerCancel={() => { pressing.current = false; }}
      onClick={() => { pressing.current = false; chatHere({ ...at.on, quote: at.text }); window.getSelection()?.removeAllRanges(); setAt(null); }}
      className="fixed z-50 flex items-center justify-center gap-1.5 rounded-full border border-line-strong bg-raised text-[13.5px] text-fg shadow-[0_6px_24px_rgba(0,0,0,0.5)] outline-none hover:bg-[#18181c] focus-visible:border-fg-4">
      <MessageCircle className="size-4 text-fg-3" />Chat about this
    </button>,
    document.body);
}
