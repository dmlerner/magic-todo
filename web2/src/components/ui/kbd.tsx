import { cn } from "@/lib/utils";

/** `hint`: an ambient reminder on a button or box (not inside a picker or the palette); hidden
 *  unless Settings > Keyboard hints is on (lib/prefs.ts, index.css). */
export function Kbd({ children, className, hint }: { children: React.ReactNode; className?: string; hint?: boolean }) {
  return (
    <kbd className={cn("inline-flex h-5 min-w-5 items-center justify-center rounded-[5px] border border-line-strong bg-well px-1.5 font-mono text-[11px] font-medium text-fg-3 pointer-coarse:hidden", hint && "key-hint", className)}>
      {children}
    </kbd>
  );
}
