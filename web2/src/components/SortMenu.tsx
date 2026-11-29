// The sort button on every list screen (todo 7y9a): pick a field, pick it again to flip the
// direction. The choice is kept per screen on this device (lib/sort). Lit when not the default.
import { ArrowDown, ArrowDownUp, ArrowUp, Check } from "lucide-react";
import { Menu, MenuContent, MenuItem, MenuLabel, MenuSeparator, MenuTrigger } from "@/components/ui/menu";
import { DIRECTION_LABEL, isDefault, pick, setSort, SORT_KEYS, SORT_LABEL, type SortKey } from "@/lib/sort";
import { useSort } from "@/lib/use-sort";
import { cn } from "@/lib/utils";

/** `fields`: the fields this screen offers (default: all but "completed", which only lists of
 *  finished tasks need). `phone`: a 44 px icon button for the phone's header line. `compact`: inside
 *  a section's heading line (subtasks), without making the line taller. `note`: what a sort switches off
 *  on this screen (Tasks: drag to reorder), shown in the menu while sorted. */
/** The same choices as chips, for the phone's Filter sheet (MTD-7ln4cv): a field, tapped again to flip it. */
export function SortChips({ screen, fields, defaultLabel, note, Chip }: { screen: string; fields?: SortKey[]; defaultLabel?: string; note?: string;
  Chip: (p: { on: boolean; onClick: () => void; children: React.ReactNode } & Record<string, unknown>) => React.ReactNode }) {
  const sort = useSort(screen);
  const keys = fields ?? SORT_KEYS.filter((k) => k !== "completed");
  const Dir = sort.desc ? ArrowDown : ArrowUp;
  return (
    <>
      {(["default", ...keys.filter((k) => k !== "default")] as SortKey[]).map((k) => {
        const on = sort.key === k;
        return (
          <Chip key={k} on={on} data-sort-key={k} title={on && k !== "default" ? `${DIRECTION_LABEL[k][sort.desc ? 1 : 0]}; tap to flip` : undefined}
            onClick={() => setSort(screen, pick(sort, k))}>
            {k === "default" && defaultLabel ? defaultLabel : SORT_LABEL[k]}{on && k !== "default" && <Dir />}
          </Chip>
        );
      })}
      {!isDefault(sort) && note && <p data-testid="sort-note" className="w-full text-[12.5px] text-fg-3">{note}</p>}
    </>
  );
}

export function SortMenu({ screen, fields, phone, compact, defaultLabel, note }: { screen: string; fields?: SortKey[]; phone?: boolean; compact?: boolean; defaultLabel?: string; note?: string }) {
  const sort = useSort(screen);
  const keys = fields ?? SORT_KEYS.filter((k) => k !== "completed");
  const on = !isDefault(sort);
  const Dir = sort.desc ? ArrowDown : ArrowUp;
  const label = on ? `Sorted by ${SORT_LABEL[sort.key].toLowerCase()}, ${DIRECTION_LABEL[sort.key][sort.desc ? 1 : 0].toLowerCase()}` : "Sort";
  return (
    <Menu>
      <MenuTrigger aria-label={label} title={label} data-testid="sort-menu" data-sort={on ? `${sort.key}:${sort.desc ? "desc" : "asc"}` : "default"}
        className={cn("flex shrink-0 items-center gap-1.5 rounded-full text-fg-2 hover:bg-white/[0.06] data-[state=open]:bg-white/[0.08]",
          phone ? "size-11 justify-center" : compact ? "-my-2 h-8 px-2 text-[12.5px] text-fg-3" : "h-8 px-2.5 text-[13px]", on && "text-fg")}>
        {on ? <Dir className={phone ? "size-[20px]" : compact ? "size-3.5" : "size-4"} /> : <ArrowDownUp className={phone ? "size-[20px]" : compact ? "size-3.5" : "size-4"} />}
        {!phone && <span>{on ? SORT_LABEL[sort.key] : "Sort"}</span>}
      </MenuTrigger>
      <MenuContent>
        <MenuLabel>Sort by</MenuLabel>
        {(["default", ...keys.filter((k) => k !== "default")] as SortKey[]).map((k) => (
          <MenuItem key={k} onSelect={() => setSort(screen, pick(sort, k))} className={cn(sort.key === k && "text-fg")}
            hint={sort.key === k && k !== "default" ? DIRECTION_LABEL[k][sort.desc ? 1 : 0] : undefined}>
            <span data-sort-key={k} className="flex items-center gap-2.5">
              {sort.key === k ? <Check /> : <span className="size-4" />}
              {k === "default" && defaultLabel ? defaultLabel : SORT_LABEL[k]}
            </span>
          </MenuItem>
        ))}
        {on && <>
          <MenuSeparator />
          <MenuItem onSelect={() => setSort(screen, { ...sort, desc: !sort.desc })}>
            <ArrowDownUp />{DIRECTION_LABEL[sort.key][sort.desc ? 0 : 1]}
          </MenuItem>
          {note && <p data-testid="sort-note" className="max-w-56 px-3 py-1.5 text-[12.5px] text-fg-3">{note}</p>}
        </>}
      </MenuContent>
    </Menu>
  );
}

/** The same button for a list whose fields are its own, not a task's (Projects: Activity, ETA..., MTD-i3hy0d):
 *  one pick from `options`, kept by the screen. Looks and sits like SortMenu, lit when not the first option. */
export function ChoiceSortMenu<K extends string>({ options, value, onChange, phone, testid = "sort-menu" }: {
  options: { key: K; label: string }[]; value: K; onChange: (k: K) => void; phone?: boolean; testid?: string;
}) {
  const cur = options.find((o) => o.key === value) ?? options[0];
  const on = cur.key !== options[0].key;
  const label = `Sort: ${cur.label}`;
  return (
    <Menu>
      <MenuTrigger aria-label={label} title={label} data-testid={testid} data-sort={cur.key}
        className={cn("flex shrink-0 items-center gap-1.5 rounded-full text-fg-2 hover:bg-white/[0.06] data-[state=open]:bg-white/[0.08]",
          phone ? "size-11 justify-center" : "h-8 px-2.5 text-[13px]", on && "text-fg")}>
        <ArrowDownUp className={phone ? "size-[20px]" : "size-4"} />
        {!phone && <span>{on ? cur.label : "Sort"}</span>}
      </MenuTrigger>
      <MenuContent>
        <MenuLabel>Sort by</MenuLabel>
        {options.map((o) => (
          <MenuItem key={o.key} onSelect={() => onChange(o.key)} className={cn(cur.key === o.key && "text-fg")}>
            <span data-sort-key={o.key} className="flex items-center gap-2.5">{cur.key === o.key ? <Check /> : <span className="size-4" />}{o.label}</span>
          </MenuItem>
        ))}
      </MenuContent>
    </Menu>
  );
}
