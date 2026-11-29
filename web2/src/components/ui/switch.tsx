import * as S from "@radix-ui/react-switch";
import { cn } from "@/lib/utils";

export function Switch({ checked, onCheckedChange, className, id, disabled, "aria-label": label }: { checked: boolean; onCheckedChange: (v: boolean) => void; className?: string; id?: string; disabled?: boolean; "aria-label"?: string }) {
  return (
    <S.Root id={id} checked={checked} onCheckedChange={onCheckedChange} disabled={disabled} aria-label={label}
      className={cn("relative h-[26px] w-[44px] shrink-0 rounded-full bg-well shadow-[inset_0_0_0_1px_var(--color-line-strong)] transition-colors duration-200 data-[state=checked]:bg-accent data-[state=checked]:shadow-none", className)}>
      <S.Thumb className="block size-[20px] translate-x-[3px] rounded-full bg-fg-2 shadow-sm transition-transform duration-200 ease-(--ease-spring) data-[state=checked]:translate-x-[21px] data-[state=checked]:bg-accent-ink" />
    </S.Root>
  );
}
