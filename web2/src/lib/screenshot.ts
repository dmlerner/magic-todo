// The page screenshot a bug report carries (MTD-dpj2xj). Taken the moment the Report sheet is asked for
// (ui-state's setReport), so it shows the page as Alex saw it, not the sheet: the sheet and its overlay
// (`noShot`), open menus and tooltips are left out of the copy. modern-screenshot is a lazy chunk, loaded
// only when a report is started. The result is a JPEG data: URL, or null when the browser could not do it
// (a report never waits on or fails for its screenshot).

let pending: Promise<string | null> | null = null;

/** Start a screenshot of the page now; the Report sheet picks it up with `currentShot()`. */
export function startShot(): void {
  pending = shoot();
}

/** The screenshot started last (null: none started). */
export const currentShot = () => pending;

/** What to leave out: anything marked `data-no-shot` and Radix popups (menus, tooltips, popovers). */
export function keep(node: Node): boolean {
  if (!(node instanceof Element)) return true;
  return !node.hasAttribute("data-no-shot") && !node.hasAttribute("data-radix-popper-content-wrapper");
}

async function shoot(): Promise<string | null> {
  try {
    const { domToJpeg } = await import("./screenshot-lib");
    const body = document.body;
    return await domToJpeg(body, {
      width: window.innerWidth, height: window.innerHeight,
      scale: Math.min(window.devicePixelRatio || 1, 2), quality: 0.8,
      backgroundColor: getComputedStyle(body).backgroundColor || "#0b0b0c",
      filter: keep,
      style: { margin: "0" },   // the copy of <body> otherwise gets the default 8px margin
      features: { restoreScrollPosition: true, copyScrollbar: false },
      timeout: 8000,
    });
  } catch (e) {
    console.warn("report screenshot failed", e);
    return null;
  }
}
