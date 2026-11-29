import * as T from "@radix-ui/react-tooltip";
import type { ReactNode } from "react";

export const TooltipProvider = T.Provider;

export function Tip({ children, label }: { children: ReactNode; label: ReactNode }) {
  return (
    <T.Root delayDuration={400}>
      <T.Trigger asChild>{children}</T.Trigger>
      <T.Portal>
        <T.Content sideOffset={6} className="z-50 rounded-md border border-line-strong bg-overlay px-2 py-1 text-[12px] text-fg-2 shadow-lg">{label}</T.Content>
      </T.Portal>
    </T.Root>
  );
}
