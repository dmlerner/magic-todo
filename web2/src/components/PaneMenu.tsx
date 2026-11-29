// The pane menu (docs/design-panes.md 6.2): Full screen, Pop out, Copy link, Hide. One component every pane
// header's "..." menu drops in (`PaneItems` inside a menu that exists, `PaneMenu` as a menu of its own).
// Names and keys come from src/verbs.ts; what is offered is decided by usePane.
import { Ellipsis, EyeOff, Minimize2 } from "lucide-react";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@/components/ui/menu";
import { Button } from "@/components/ui/button";
import { verbIcon } from "@/components/verbIcons";
import { setParam } from "@/lib/router";
import { usePane } from "@/lib/usePane";
import { useUI } from "@/ui-state";
import { cn } from "@/lib/utils";
import type { PaneRef } from "@/lib/pane";
import { keyCaps, verb } from "@/verbs";

const hint = (id: string, inverse = false) => {
  const keys = inverse ? verb(id).inverse?.keys?.map((k) => k.join(" ")) : keyCaps(id);
  return keys?.join(" or ") || undefined;
};

/** The menu items for `refv`: only those that apply (Full screen is not offered where the item fills the window;
 *  Always open full screen only while full screen,
 *  Pop out not on a phone, Pin to home screen only in the Android app, Hide not on a screen). `onHidden`: called after Hide, for a pane that closes itself
 *  (TaskPage arms Advance first, as Archive does). */
export function PaneItems({ refv, onHidden, noHide }: { refv: PaneRef | null; onHidden?: () => void; noHide?: boolean }) {
  const p = usePane(refv);
  const full = verb("full"), FullIcon = p.isFull ? Minimize2 : verbIcon("full");
  const AlwaysIcon = verbIcon("fullalways"), HideIcon = verbIcon("hide"), PopIcon = verbIcon("popout"), PinIcon = verbIcon("pin"), LinkIcon = verbIcon("link");
  return (
    <>
      {p.canFull && <MenuItem onSelect={p.toggleFull} hint={hint("full", p.isFull)}><FullIcon />{p.isFull ? full.inverse!.name : full.name}</MenuItem>}
      {p.canAlways && <MenuItem onSelect={p.toggleAlwaysFull}><AlwaysIcon />{p.alwaysFull ? verb("fullalways").inverse!.name : verb("fullalways").name}</MenuItem>}
      {p.canPop && <MenuItem onSelect={p.popOut} hint={hint("popout")}><PopIcon />{verb("popout").name}</MenuItem>}
      {p.canPin && <MenuItem onSelect={p.pin}><PinIcon />{verb("pin").name}</MenuItem>}
      {p.canLink && <MenuItem onSelect={p.copyLink} hint={hint("link")}><LinkIcon />{verb("link").name}</MenuItem>}
      {p.canHide && !noHide && (
        <MenuItem onSelect={() => { const was = p.hidden; p.toggleHidden(); if (!was) onHidden?.(); }} hint={hint("hide")}>
          <HideIcon />{p.hidden ? verb("hide").inverse!.name : verb("hide").name}
        </MenuItem>
      )}
    </>
  );
}

/** A "..." button of its own holding the pane items. */
/** `noHide`: leave Hide out (a question waiting on Alex is never hidden). */
export function PaneMenu({ refv, onHidden, noHide }: { refv: PaneRef | null; onHidden?: () => void; noHide?: boolean }) {
  return (
    <Menu>
      <MenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label="More" data-testid="pane-menu"><Ellipsis /></Button>
      </MenuTrigger>
      <MenuContent><PaneItems refv={refv} onHidden={onHidden} noHide={noHide} /></MenuContent>
    </Menu>
  );
}

/** The way out of the `?full=1` solo layout: drawn at the right end of an item's bar or a screen's header while in it
 *  (nothing elsewhere). Esc and the full key do the same (keyboard.ts). */
export function FullExit({ className }: { className?: string }) {
  const { solo } = useUI();
  if (solo !== "full") return null;
  const name = verb("full").inverse!.name, keys = hint("full", true);
  return (
    <Button variant="ghost" size="icon" className={className} onClick={() => setParam("full", null)} aria-label={name} title={keys ? `${name} (${keys})` : name} data-testid="full-exit">
      <Minimize2 />
    </Button>
  );
}

/** The quiet "..." of something inside a screen or an item (a section's header, a part of the detail; design 10, F1):
 *  drawn on hover with a mouse, opened by a long-press on touch (the caller's `useLongPress` sets `open`), so nothing
 *  new is always on show. Its accessible name leaves out the thing's own name (a part called Notes must not answer
 *  to the label "Notes"; `data-name` carries it). The trigger stays laid out on touch (invisible, not tappable) so the menu has its anchor. */
export function InsideMenu({ refv, open, onOpenChange, label, className }: { refv: PaneRef; open: boolean; onOpenChange: (v: boolean) => void; label: string; className?: string }) {
  return (
    <Menu open={open} onOpenChange={onOpenChange}>
      <MenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={refv.kind === "part" ? "Hide this part" : "Hide or link this section"} data-name={label} data-testid="inside-menu"
          className={cn("size-7 pointer-coarse:size-7 shrink-0 text-fg-3 opacity-0 focus-visible:opacity-100 data-[state=open]:opacity-100 pointer-fine:group-hover/inside:opacity-100 pointer-coarse:pointer-events-none [&_svg]:size-4", className)}>
          <Ellipsis />
        </Button>
      </MenuTrigger>
      <MenuContent><PaneItems refv={refv} /></MenuContent>
    </Menu>
  );
}

/** The quiet line at the foot of a screen or a detail saying what Hide took out of it ("2 hidden: Upkeep, Files"); it
 *  opens the Hidden screen, where each has Unhide (design 3.2, F1). Nothing when nothing here is hidden. */
export function HiddenHere({ names, testid = "hidden-here" }: { names: string[]; testid?: string }) {
  if (!names.length) return null;
  return (
    <a href="#/hidden" data-testid={testid} className="flex min-h-9 items-center gap-2 px-1 text-[12.5px] text-fg-4 hover:text-fg-2">
      <EyeOff className="size-3.5 shrink-0" /><span className="truncate">{names.length} hidden: {names.join(", ")}</span>
    </a>
  );
}
