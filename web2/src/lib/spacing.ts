// How wide the content may grow and how much side padding it gets: two per-device choices in
// Settings > This device (todo 696d). Pure, so node can test it (tests/spacing.test.ts); App.tsx
// writes `spacingVars` onto <html> as CSS variables and the screens read them:
//   --content-max   a list screen (Today, Tasks, History, ...) beside an open detail pane
//   --content-solo  the same list when the desktop shows no detail pane (todo q462)
//   --page-max      one item read as a page or pane (task, ticket, job, a chat) and its composer
//   --wide-max      Settings and the capture bar above it, on the desktop
//   --pad-x         the side padding of all of those
// "narrow" is the width every screen had before todo znds; "full" is znds's no cap at all, which
// Alex found too wide (696d). "medium", the default, sits between.

export type Width = "narrow" | "medium" | "wide" | "full";
export type Padding = "tight" | "normal" | "roomy" | "extra";
export type SpacingLayout = "phone" | "tablet" | "desktop";

export const WIDTHS: { v: Width; label: string }[] = [
  { v: "narrow", label: "Narrow" }, { v: "medium", label: "Medium" }, { v: "wide", label: "Wide" }, { v: "full", label: "Full" },
];
export const PADDINGS: { v: Padding; label: string }[] = [
  { v: "tight", label: "Tight" }, { v: "normal", label: "Normal" }, { v: "roomy", label: "Roomy" }, { v: "extra", label: "Extra" },
];
export const DEFAULT_WIDTH: Width = "medium";
export const DEFAULT_PADDING: Padding = "normal";

const NONE = "none";
const CAPS: Record<Width, { content: string; solo: string; page: string; wide: string }> = {
  narrow: { content: "860px", solo: "1200px", page: "720px", wide: "1160px" },
  medium: { content: "1080px", solo: "1480px", page: "900px", wide: "1440px" },
  wide: { content: "1360px", solo: "1920px", page: "1160px", wide: "1920px" },
  full: { content: NONE, solo: NONE, page: NONE, wide: NONE },
};
// px per side; "normal" is what the app always used (px-4 on the phone, px-6 elsewhere).
const PADS: Record<Padding, { phone: number; other: number }> = {
  tight: { phone: 8, other: 12 },
  normal: { phone: 16, other: 24 },
  roomy: { phone: 24, other: 48 },
  extra: { phone: 32, other: 96 },
};

export const asWidth = (v: unknown): Width => (typeof v === "string" && v in CAPS ? (v as Width) : DEFAULT_WIDTH);
export const asPadding = (v: unknown): Padding => (typeof v === "string" && v in PADS ? (v as Padding) : DEFAULT_PADDING);

/** The CSS variables for one device. The phone is always as wide as its screen; only its padding changes. */
export function spacingVars(width: Width, padding: Padding, layout: SpacingLayout): Record<string, string> {
  const c = layout === "phone" ? CAPS.full : CAPS[asWidth(width)];
  const p = PADS[asPadding(padding)];
  return {
    "--content-max": c.content,
    "--content-solo": c.solo,
    "--page-max": c.page,
    "--wide-max": c.wide,
    "--pad-x": `${layout === "phone" ? p.phone : p.other}px`,
  };
}
