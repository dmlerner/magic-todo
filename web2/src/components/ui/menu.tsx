import * as M from "@radix-ui/react-dropdown-menu";
import * as P from "@radix-ui/react-popover";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export const Menu = M.Root;
export const MenuTrigger = M.Trigger;
export const Popover = P.Root;
export const PopoverTrigger = P.Trigger;

const panel = "z-50 min-w-[220px] overflow-hidden rounded-lg border border-line-strong bg-overlay p-1 shadow-[0_20px_60px_-12px_rgba(0,0,0,1)] outline-none data-[state=open]:animate-[dialog-in_140ms_var(--ease-out)]";

export function MenuContent({ children, className, align = "end" }: { children: ReactNode; className?: string; align?: "start" | "end" | "center" }) {
  return (
    <M.Portal>
      <M.Content align={align} sideOffset={6} className={cn(panel, className)}>{children}</M.Content>
    </M.Portal>
  );
}

export function MenuItem({ children, onSelect, className, hint }: { children: ReactNode; onSelect?: () => void; className?: string; hint?: ReactNode }) {
  return (
    <M.Item onSelect={onSelect} className={cn("flex h-9 cursor-pointer select-none items-center gap-2.5 rounded-md px-2.5 text-[14px] text-fg-2 outline-none data-[highlighted]:bg-white/[0.07] data-[highlighted]:text-fg pointer-coarse:h-12 [&_svg]:size-4 [&_svg]:text-fg-3", className)}>
      {children}
      {hint && <span className="ml-auto pl-4 text-[12px] text-fg-3 tnum">{hint}</span>}
    </M.Item>
  );
}

export function MenuLabel({ children }: { children: ReactNode }) {
  return <M.Label className="px-2.5 pb-1 pt-2 text-[12px] font-medium text-fg-3">{children}</M.Label>;
}
export const MenuSeparator = () => <M.Separator className="my-1 h-px bg-line" />;

export function PopoverContent({ children, className, align = "start" }: { children: ReactNode; className?: string; align?: "start" | "end" | "center" }) {
  return (
    <P.Portal>
      <P.Content align={align} sideOffset={6} className={cn(panel, "p-2", className)}>{children}</P.Content>
    </P.Portal>
  );
}
