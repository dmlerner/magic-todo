import { DETAIL, SIDEBAR, usePaneWidth } from "@/lib/prefs";
import { useInnerWidth } from "@/lib/media";
import { useUI } from "@/ui-state";

/** The seven-column week needs 140 px a column: it shows when the content is 980 px wide or more (design 4.3).
 *  Desktop measures what is left of the window after the sidebar and, while an item is open beside it, the
 *  detail pane (UI 9: the calendar opens items in the pane too, not a dialog); a tablet after its rail (an
 *  open item is a page over it). A phone never. */
export function useCalWide(): boolean {
  const w = useInnerWidth();
  const [sideW] = usePaneWidth(SIDEBAR);
  const [detailW] = usePaneWidth(DETAIL);
  const { layout, route } = useUI();
  const open = !!route.task || route.params.has("pt");
  return layout !== "phone" && w - (layout === "desktop" ? sideW + 1 + (open ? detailW + 1 : 0) : 84) >= 980;
}
