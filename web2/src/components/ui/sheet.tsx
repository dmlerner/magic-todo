// Sheets and dialogs on Radix Dialog. A sheet slides from the right (tablet task page) or the
// bottom (phone pickers); a dialog is centred (command palette).
// `noShot`: left out of the page screenshot a bug report takes (lib/screenshot.ts).
import * as D from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export const Dialog = D.Root;
export const DialogTrigger = D.Trigger;
export const DialogClose = D.Close;
export const DialogTitle = D.Title;
export const DialogDescription = D.Description;

export function Overlay({ className, noShot }: { className?: string; noShot?: boolean }) {
  return <D.Overlay data-no-shot={noShot || undefined} className={cn("fixed inset-0 z-40 bg-black/70 backdrop-blur-[2px] data-[state=open]:animate-[fade-up_160ms_ease-out]", className)} />;
}

export function SheetContent({ side = "right", children, className, title, noShot }: { side?: "right" | "bottom"; children: ReactNode; className?: string; title: string; noShot?: boolean }) {
  return (
    <D.Portal>
      <Overlay noShot={noShot} />
      <D.Content
        aria-describedby={undefined}
        data-no-shot={noShot || undefined}
        onOpenAutoFocus={(e) => side === "right" && e.preventDefault()}
        className={cn(
          "fixed z-50 flex flex-col bg-canvas outline-none",
          side === "right" && "inset-y-0 right-0 w-[min(620px,88vw)] border-l border-line shadow-[-24px_0_80px_-20px_rgba(0,0,0,0.9)] data-[state=open]:animate-[sheet-in-right_260ms_var(--ease-out)]",
          side === "bottom" && "inset-x-0 bottom-0 max-h-[85vh] rounded-t-xl border-t border-line-strong bg-overlay pb-[env(safe-area-inset-bottom)] data-[state=open]:animate-[sheet-in-bottom_260ms_var(--ease-out)]",
          className,
        )}
      >
        <D.Title className="sr-only">{title}</D.Title>
        {children}
      </D.Content>
    </D.Portal>
  );
}

export function DialogContent({ children, className, title, noShot }: { children: ReactNode; className?: string; title: string; noShot?: boolean }) {
  return (
    <D.Portal>
      <Overlay noShot={noShot} />
      <D.Content
        aria-describedby={undefined}
        data-no-shot={noShot || undefined}
        className={cn("fixed left-1/2 top-[14vh] z-50 w-[min(640px,calc(100vw-24px))] -translate-x-1/2 overflow-hidden rounded-xl border border-line-strong bg-overlay shadow-[0_30px_120px_-20px_rgba(0,0,0,1),0_0_0_1px_rgba(255,255,255,0.02)] outline-none data-[state=open]:animate-[dialog-in_200ms_var(--ease-out)]", className)}
      >
        <D.Title className="sr-only">{title}</D.Title>
        {children}
      </D.Content>
    </D.Portal>
  );
}

export function SheetClose({ className }: { className?: string }) {
  return (
    <D.Close className={cn("grid size-10 place-items-center rounded-md text-fg-3 hover:bg-white/[0.06] hover:text-fg", className)} aria-label="Close">
      <X className="size-5" />
    </D.Close>
  );
}
