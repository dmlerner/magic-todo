// Pieces the chat screens share (screens/Chat.tsx, the new-chat screen), and a chat's erase-on-leave. An open
// chat is drawn by the task page (screens/TaskPage.tsx ChatFrame, MTD-lutage): one frame, one transcript.
import { ArrowLeft } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { enc } from "@/data/api";
import { useStore } from "@/data/store";
import type { Task } from "@/data/types";
import { Button } from "@/components/ui/button";
import { enterChat, isIncognito, keepOf } from "@/data/incognito";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";

/** The drop highlight over a chat screen while files are dragged onto it. */
export const dropRing = (over: boolean) => cn("flex h-full min-h-0 flex-col bg-canvas", over && "shadow-[inset_0_0_0_2px_var(--color-accent)]");



export function Header({ title, sub, onBack, children }: { title: ReactNode; sub?: ReactNode; onBack: () => void; children?: ReactNode }) {
  const phone = useUI().layout === "phone";
  return (
    <header className={cn("flex shrink-0 flex-wrap items-center gap-x-1 gap-y-1 border-b border-line bg-canvas/90 backdrop-blur-xl", phone ? "min-h-14 px-1.5 pt-[env(safe-area-inset-top)]" : "min-h-14 px-4 py-1")}>
      <Button variant="ghost" size="icon" onClick={onBack} aria-label="Back"><ArrowLeft className="!size-[22px]" /></Button>
      <div className="min-w-0 flex-1 px-1">
        <h1 className="truncate text-[16px] font-semibold leading-5 text-fg">{title}</h1>
        {sub && <div className="flex min-w-0 items-center gap-2 truncate text-[12.5px] leading-[17px] text-fg-3">{sub}</div>}
      </div>
      {children}
    </header>
  );
}

export function Composer({ children }: { children: ReactNode }) {
  const phone = useUI().layout === "phone";
  return <div className={cn("shrink-0 border-t border-line bg-canvas/95 backdrop-blur-xl", phone ? "px-3 pb-[max(10px,env(safe-area-inset-bottom))] pt-2.5" : "px-5 pb-3 pt-3")}>{children}</div>;
}

/** Erase an erase-on-leave incognito chat when Alex navigates away from it or closes the page (todo qfg2).
 *  Backgrounding the app is not leaving; the server's idle timer is the backup. The chat is drawn by the task
 *  page (screens/TaskPage.tsx ChatFrame, UI 9): the same frame and transcript as a Claude task. */
export function useChatLeave(t: Task | undefined) {
  const { eraseChat, readOnly } = useStore();
  const eraseOnLeave = useRef(false);
  eraseOnLeave.current = !!t && isIncognito(t) && keepOf(t) === null && !readOnly;
  const id = t?.id;
  useEffect(() => {
    if (!id) return;
    const leaveNow = enterChat(id, () => eraseOnLeave.current, (x) => { void eraseChat(x, true); });
    const onHide = () => { if (eraseOnLeave.current) void fetch(`/api/chats/${enc(id)}`, { method: "DELETE", keepalive: true }).catch(() => {}); };
    window.addEventListener("pagehide", onHide);
    return () => { window.removeEventListener("pagehide", onHide); leaveNow(); };
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
}
