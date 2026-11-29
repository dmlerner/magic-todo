// The Android app's shell (`window.MagicTodoAndroid`: the Bridge in android/mobile/.../MainActivity.kt;
// docs/design-panes.md F7). Its WebView has one window, so Pop out becomes Pin to home screen, Copy link copies and
// opens the share sheet, and the `?full=1` solo layout also hides the system bars. null in a browser, and in an
// app built before F7 (everything then behaves as in a browser). Pure: node's tests load it.
import type { PaneRef } from "./pane.ts";

export type AndroidShell = {
  setFullScreen(on: boolean): void;
  canPin(): boolean;
  /** `route`: `/i/<kind>/<id>` (refPath); `icon`: today, view, claude or task. */
  pin(route: string, label: string, icon: string): void;
  shareLink(url: string, title: string): void;
};

export const androidShell = (): AndroidShell | null => {
  const b = typeof window === "undefined" ? undefined : (window as unknown as { MagicTodoAndroid?: AndroidShell }).MagicTodoAndroid;
  return b && typeof b.pin === "function" ? b : null;
};

/** The launcher icon of a pinned ref. `claude`: the task is a chat or Claude's. */
export function pinIcon(r: PaneRef, claude = false): "today" | "view" | "claude" | "task" {
  switch (r.kind) {
    case "task": case "run": return claude ? "claude" : "task";
    case "ticket": case "job": case "project": case "state": return "claude";
    case "view": case "screen": case "section": return r.id === "today" ? "today" : "view";
    default: return "view";
  }
}

/** The shortcut's name: the task's title when the app has it, a doc's file name, else the id ("Today" for a screen). */
export function pinLabel(r: PaneRef, title?: string | null): string {
  if (title?.trim()) return title.trim();
  if (r.kind === "doc") return r.id.split("/").pop() || r.id;
  if (r.kind === "ticket") return r.id.split(":").pop() || r.id;
  if (r.kind === "screen" || r.kind === "view") return r.id.charAt(0).toUpperCase() + r.id.slice(1);
  return r.id;
}
