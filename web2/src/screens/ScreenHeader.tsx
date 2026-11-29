import { Bug, ChevronDown, Hand, ListFilter, ListTree, MoreHorizontal, RefreshCw, Search } from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { useTabTitle } from "@/lib/use-tab-title";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@/components/ui/menu";
import { FullExit, PaneItems } from "@/components/PaneMenu";
import { SortMenu } from "@/components/SortMenu";
import type { SortKey } from "@/lib/sort";
import { useStore } from "@/data/store";
import { hidesSubtasks } from "@/data/selectors";
import { screenRefOf } from "@/lib/usePane";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";

/** The one Find (docs/design-declutter.md): it opens the screen's find line (which also goes to places: Ready, a
 *  list, a tag), or, on a screen without one, Tasks with it. Phone: an icon; wider: a small "Find /" pill. */
function FindButton({ phone }: { phone: boolean }) {
  const { focusSearch } = useUI();
  return phone ? (
    <button type="button" aria-label="Find" data-testid="find-open" onClick={focusSearch} className="grid size-11 shrink-0 place-items-center rounded-full text-fg-2 hover:bg-white/[0.06]">
      <Search className="size-[21px]" />
    </button>
  ) : (
    <button type="button" aria-label="Find" data-testid="find-open" onClick={focusSearch} title="Find, or go to a place (/)"
      className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border border-line-strong px-3 text-[13px] text-fg-2 hover:border-fg-4 hover:text-fg">
      <Search className="size-3.5" />Find<span className="font-mono text-[11px] text-fg-4">/</span>
    </button>
  );
}

/** Filter beside Find: shown while the screen's FilterBar is mounted; opens its sheet. Lit, with the count, while terms are on. */
function FilterButton({ phone }: { phone: boolean }) {
  const { filterHere, openFilter } = useUI();
  if (filterHere === null) return null;
  const on = filterHere > 0;
  return phone ? (
    <button type="button" aria-label="Filter" data-testid="filter-open" onClick={openFilter} className={cn("relative grid size-11 shrink-0 place-items-center rounded-full hover:bg-white/[0.06]", on ? "text-fg" : "text-fg-2")}>
      <ListFilter className="size-[21px]" />
      {on && <span className="absolute right-1.5 top-1.5 grid min-w-4 place-items-center rounded-full bg-fg px-1 text-[10px] font-semibold leading-4 text-bg tnum">{filterHere}</span>}
    </button>
  ) : (
    <button type="button" aria-label="Filter" data-testid="filter-open" onClick={openFilter} title="Filter: lists, tags, who, when, saved views"
      className={cn("inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full border px-3 text-[13px] hover:text-fg", on ? "border-fg text-fg" : "border-line-strong text-fg-2 hover:border-fg-4")}>
      <ListFilter className="size-3.5" />Filter{on && <span className="text-fg-3 tnum">{filterHere}</span>}
    </button>
  );
}

/** The menu at the top right of every list screen, the same on every layout: only the open screen's options and tools
 *  (docs/design-ground-up-ui.md 4.2; destinations are in Browse and the sidebar). */
function HeaderMenu({ className }: { className?: string }) {
  const { setHelp, setReport, layout, route } = useUI();
  const { refresh, allViews, settings, saveSettings, readOnly } = useStore();
  // Show / Hide subtasks (todo 49fc): one switch for the whole app (`show_subtasks`, saved on the server), not this screen's.
  const hidden = hidesSubtasks(settings);
  return (
    <>
      <Menu>
        <MenuTrigger aria-label="Menu" data-testid="header-menu" className={cn("grid size-11 shrink-0 place-items-center rounded-full text-fg-2 hover:bg-white/[0.06] data-[state=open]:bg-white/[0.08] md:size-8", layout === "phone" && "-mr-2", className)}>
          <MoreHorizontal className="size-[22px]" />
        </MenuTrigger>
        <MenuContent>
          <PaneItems refv={screenRefOf(route, allViews)} />
          {settings && !readOnly && <MenuItem onSelect={() => void saveSettings({ show_subtasks: hidden ? "on" : "off" })}><ListTree />{hidden ? "Show subtasks" : "Hide subtasks"}</MenuItem>}
          <MenuItem onSelect={refresh}><RefreshCw />Refresh</MenuItem>
          <MenuItem onSelect={() => setHelp(true)}><Hand />{layout === "phone" ? "Gestures" : "Keys"}</MenuItem>
          <MenuItem onSelect={() => setReport(true)}><Bug />Report a bug…</MenuItem>
        </MenuContent>
      </Menu>
    </>
  );
}

/** A phone title is a button: it opens Browse. */
function BrowseTitle({ children, className }: { children: ReactNode; className?: string }) {
  const { setBrowse } = useUI();
  return (
    <h1 className={className}>
      <button type="button" data-testid="title-browse" onClick={() => setBrowse(true)} className="inline-flex max-w-full items-center gap-1 text-left">
        <span className="min-w-0 truncate">{children}</span><ChevronDown className="size-[18px] shrink-0 text-fg-3" />
      </button>
    </h1>
  );
}

/** The screen's sort button (lib/sort): `screen` is the key its choice is kept under. */
export type HeaderSort = { screen: string; fields?: SortKey[]; defaultLabel?: string; note?: string };

/** `oneLine`: on a phone the title and its sub share one 48 px line ("Today", "Fri Nov 13": two slots).
 *  `sort`: show the sort button (todo 7y9a); the screen sorts its rows with useSort(screen). `sortMenu`: a screen
 *  whose sort is not a field order (Projects' Activity, ETA...) puts its own menu in the same place (MTD-i3hy0d). */
export function ScreenHeader({ title, sub, right, below, oneLine, sort, sortMenu, find = true }: { title: ReactNode; sub?: ReactNode; right?: ReactNode; below?: ReactNode; oneLine?: boolean; sort?: HeaderSort; sortMenu?: ReactNode; /** The screen has a find line (every list does). */ find?: boolean }) {
  const { layout, filterHere, sortHere } = useUI();
  const phone = layout === "phone";
  useTabTitle(typeof title === "string" ? title : null);
  // Phone: four icons squeezed the title ("Claude 1 needs yo…"), so where the screen also filters, Sort moves into
  // the Filter sheet as its first group (MTD-7ln4cv; a sort other than the screen's own still shows as a chip).
  const foldSort = phone && !!sort && filterHere !== null;
  const sortKey = foldSort ? JSON.stringify(sort) : "";
  useEffect(() => {
    if (!foldSort || !sort) return;
    sortHere.current = sort;
    return () => { if (sortHere.current === sort) sortHere.current = null; };
  }, [sortKey]); // eslint-disable-line react-hooks/exhaustive-deps
  // The same tools in the same order on every list (docs/design-declutter.md): Sort, Find, Filter, the menu.
  const sorter = <>{sort ? !foldSort && <SortMenu {...sort} phone={phone} /> : sortMenu}{find && <FindButton phone={phone} />}<FilterButton phone={phone} /><HeaderMenu /><FullExit /></>;
  if (phone && oneLine) {
    return (
      <header className="flex h-12 items-center justify-between gap-3 pt-[env(safe-area-inset-top)]">
        <BrowseTitle className="min-w-0 text-[18px] font-semibold leading-6 tracking-[-0.01em] text-fg">{title}{sub && <span className="ml-2 font-normal text-fg-3">{sub}</span>}</BrowseTitle>
        <span className="flex shrink-0 items-center">{sorter}</span>
      </header>
    );
  }
  return (
    <header className={cn(phone ? "pb-5 pt-[max(20px,env(safe-area-inset-top))]" : "pb-5 pt-6")}>
      <div className="flex items-end justify-between gap-4">
        <div className="min-w-0">
          {phone
            ? <BrowseTitle className="text-[30px] font-semibold leading-[36px] tracking-[-0.025em] text-fg">{title}</BrowseTitle>
            : <h1 className="text-[26px] font-semibold leading-[32px] tracking-[-0.025em] text-fg">{title}</h1>}
          {sub && <div className="mt-0.5 text-[14px] text-fg-3">{sub}</div>}
        </div>
        {!phone && <div className="flex shrink-0 items-center gap-3 pb-1">{right}{sorter}</div>}
        {phone && (
          <span className="mb-0.5 flex shrink-0 items-center">{sorter}</span>
        )}
      </div>
      {below && <div className="mt-4">{below}</div>}
    </header>
  );
}
