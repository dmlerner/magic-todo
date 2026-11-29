// Desktop (and tablet-with-keyboard) keys: the map is keymap.ts, shown by "?". Ignored while
// typing, and inside dialogs and popovers (they have their own keys), except Ctrl/Cmd-K.
import { detailHidden, listHidden, setDetailHidden, setListHidden } from "./lib/prefs";
import { positionIn } from "@/lib/advance";
import { openItem } from "@/components/Frame";
import { toggleSidePanel } from "@/components/SidePanel";
import { useEffect, useRef } from "react";
import { listId } from "@/data/lists";
import type { Spot } from "@/data/order";
import { useStore } from "@/data/store";
import { chordMap, pinHref } from "@/lib/pins";
import { go, PANE_PARAM } from "@/lib/router";
import { ancestors } from "@/data/selectors";
import { isDefault, readSort } from "@/lib/sort";
import { useUI } from "@/ui-state";
import { useVerbRun } from "@/components/verbRun";
import { repeatLast } from "@/lib/lastverb";
import { itemRefOf, paneActions, screenRefOf, setSidebarFolded, sidebarFolded } from "@/lib/usePane";
import { chatAboutThis, chatHere, listOnScreen, selectionInFrame } from "@/components/ChatAbout";

export function useKeyboard() {
  const ui = useUI();
  const store = useStore();
  const run = useVerbRun();
  const latest = useRef({ ui, store, run });
  latest.current = { ui, store, run };
  // When `g` was pressed: the key events' own times (e.timeStamp), not the clock when the handler runs, so a busy
  // page that handles `g c` late still reads it as one chord, not `c` (give the cursor's task to Claude). MTD-iwz6z2.
  const g = useRef(-Infinity);

  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const { ui, store, run } = latest.current;
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      if (mod && key === "k") { e.preventDefault(); ui.setPalette(!ui.palette); return; }
      const el = e.target as HTMLElement;
      if (el.closest("input, textarea, select, [contenteditable], [role=dialog], [role=menu], [role=listbox]") || e.altKey) return;
      if (document.body.classList.contains("dragging")) return;
      if ((key === "Enter" || key === " ") && el.closest("button, a")) return; // the focused control's own key

      const ids = ui.visibleIds.current;
      const idx = ui.cursor ? ids.indexOf(ui.cursor) : -1;
      const move = (d: number, extend = false) => {
        // a page (under 1200 px) covers the list: j / k step through the list it was opened from, as
        // the bar's previous / next do (4.4, item 6)
        const openId = ui.route.task ?? ui.route.params.get("pt");
        if (openId && ui.layout !== "desktop" && !extend) {
          const ctx = ui.listCtx.current;
          const pos = ctx && ctx.screen === ui.route.screen ? positionIn(ctx, openId) : null;
          const to = pos && (d > 0 ? pos.next : pos.prev);
          if (to) openItem(ui.route, to);
          return;
        }
        const next = ids[Math.max(0, Math.min(ids.length - 1, idx < 0 ? 0 : idx + d))];
        if (!next) return;
        if (extend) { if (ui.cursor) ui.toggleSelect(ui.cursor, true); ui.toggleSelect(next, true); }
        ui.setCursor(next);
        document.querySelector(`[data-task="${next}"]`)?.scrollIntoView({ block: "nearest" });
        if (ui.layout === "desktop" && ui.route.task && !extend) ui.open(next);
      };
      const targets = ui.targets();
      const one = targets.length === 1 ? targets[0] : ui.cursor ?? ui.route.task;
      // Every verb works on the selection (else the cursor's task, else the open one) with the detail closed, through
      // the one runner the sheet, the bars and the swipes use (components/verbRun.ts; 4.5, item 1).
      const verbKey = (spec: string) => { if (targets.length && run(spec, targets)) e.preventDefault(); };
      // Chat about this (UI 15b): selected text in a frame (quoted), else the selection of rows, else the open
      // ticket, else the cursor's or the open task, else the list on screen (its name, filter and ids).
      const chatKey = (): boolean => {
        const picked = selectionInFrame();
        if (picked) { chatHere({ ...picked.on, quote: picked.text }); return true; }
        if (ui.selected.size) return run("chat", targets);
        const pt = ui.route.params.get("pt");
        if (pt && !pt.startsWith("job:")) { chatHere({ ticket: pt }); return true; } // a job (?pt=job:<name>) has no chat target yet: its composer is the chat
        if (targets.length) return run("chat", targets);
        const v = listOnScreen(ui.listCtx.current, ui.route.screen);
        if (v) { chatAboutThis({ view: v }); return true; }
        return false;
      };

      // The pane verbs (docs/design-panes.md 6): the open item, else (Hide, Copy link) the cursor's task, else the screen.
      const paneRef = (cursorToo: boolean) => itemRefOf(ui.route) ?? (cursorToo && ui.cursor ? { kind: "task" as const, id: ui.cursor } : null) ?? screenRefOf(ui.route, store.allViews);
      const paneKey = (what: "full" | "popout" | "link") => {
        const p = paneActions(paneRef(what === "link"), { ui, store });
        const can = what === "full" ? p.canFull : what === "popout" ? p.canPop : true;
        if (!can) return;
        e.preventDefault();
        (what === "full" ? p.toggleFull : what === "popout" ? p.popOut : p.copyLink)();
      };
      // Hide: the selection, else the open item, else the cursor's task. Hiding the open task arms Advance, as Archive does.
      const hideKey = () => {
        const refs = ui.selected.size ? [...ui.selected].map((id) => ({ kind: "task" as const, id })) : [itemRefOf(ui.route) ?? (ui.cursor ? { kind: "task" as const, id: ui.cursor } : null)].filter((x) => !!x);
        const acts = refs.map((r) => ({ r, p: paneActions(r, { ui, store }) })).filter((x) => x.p.canHide);
        if (!acts.length) return;
        e.preventDefault();
        const hiding = acts.some((x) => !x.p.hidden);   // a mixed selection hides all; unhide only when all are hidden
        for (const { r, p } of acts) {
          if (hiding && !p.hidden) { if (r.kind === "task" && r.id === ui.route.task) ui.arm(r.id); p.hide(); }
          else if (!hiding) p.unhide();
        }
      };

      // Hand order with Ctrl/Cmd + arrows, among the siblings shown (the Tasks tree).
      if (mod && ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(key)) {
        if (ui.route.screen !== "all" || !ui.cursor || !store.online || !isDefault(readSort("everything"))) return; // hand order needs the server, and a sorted screen is not in hand order
        e.preventDefault();
        const t = store.task(ui.cursor);
        if (!t) return;
        const sibs = ids.map((id) => store.task(id)!).filter((x) => x && x.parent === t.parent && (t.parent || listId(x) === listId(t)));
        const i = sibs.findIndex((x) => x.id === t.id);
        let spot: Spot | null = null;
        if (key === "ArrowUp" && i > 0) spot = { before: sibs[i - 1].id };
        if (key === "ArrowDown" && i >= 0 && i < sibs.length - 1) spot = { after: sibs[i + 1].id };
        if (key === "ArrowRight" && i > 0) spot = { into: sibs[i - 1].id };
        if (key === "ArrowLeft" && t.parent) spot = { after: t.parent };
        if (spot) store.place([t.id], spot);
        return;
      }
      if (mod && key === "a") { e.preventDefault(); ui.selectAll(); return; }
      if (mod && key === "z") { e.preventDefault(); if (store.lastAction) store.undoAction(); else void store.undoLast(); return; }
      if (mod) return;

      if (e.timeStamp - g.current < 900) {
        g.current = -Infinity;
        if (key === "p" || key === "o") {   // up to the parent / out to the root of the open task (else the cursor's)
          const from = store.task(ui.route.task ?? one ?? "");
          const chain = from ? ancestors(from, store.task) : [];
          const up = key === "p" ? chain[chain.length - 1] : chain[0];
          if (up) { e.preventDefault(); ui.setCursor(up.id); ui.open(up.id); }
          return;
        }
        if (key === "s") { e.preventDefault(); go("settings"); return; }
        const pin = chordMap(store.pins).get(key);   // a pinned view's letter, or its place 1 to 9 (lib/pins.ts)
        if (pin) { e.preventDefault(); location.hash = pinHref(pin); }
        return;
      }
      if (e.shiftKey && (key === "j" || key === "ArrowDown")) { e.preventDefault(); move(1, true); return; }
      if (e.shiftKey && (key === "k" || key === "ArrowUp")) { e.preventDefault(); move(-1, true); return; }
      // Shifted letters (4.10): Repeat…, Chat about this, Mark read, Mark unread.
      if (e.shiftKey && /^[a-z]$/.test(key)) {
        const spec = ({ r: "repeat", c: "chat", i: "seen", u: "unseen" } as Record<string, string>)[key];
        if (spec === "chat") { if (chatKey()) e.preventDefault(); }   // anything: a selection, a ticket, the view
        else if (spec) verbKey(spec);
        return;
      }
      switch (key) {
        case "j": case "ArrowDown": e.preventDefault(); move(1); break;
        case "k": case "ArrowUp": e.preventDefault(); move(-1); break;
        case "x": verbKey("done"); break;
        case "s": verbKey("snooze"); break;
        case "c": verbKey("claude"); break;
        case "Delete": case "Backspace": verbKey("archive"); break;
        case "u": if (!store.readOnly) { if (store.lastAction) store.undoAction(); else void store.undoLast(); } break;
        // a value verb is the line with its chip (UI 14); `p` takes 1, 2 or 3 there
        case "p": verbKey("priority"); break;
        case "d": verbKey("due"); break;
        case "m": verbKey("move"); break;
        case "l": verbKey("list"); break;
        case "t": verbKey("tags"); break;
        case "b": verbKey("block"); break;
        case "r": verbKey("reply"); break;
        case "a": verbKey("subtask"); break;
        case "F2": verbKey("rename"); break;
        case ".": if (!store.readOnly && repeatLast(targets.filter((id) => store.task(id)), store)) e.preventDefault(); break;
        case "e": case "Enter": if (ui.cursor) ui.open(ui.cursor); break;
        case " ": if (ui.cursor) { e.preventDefault(); ui.toggleSelect(ui.cursor); } break;
        case "n": e.preventDefault(); ui.focusCapture(); break;
        case "/": {
          // `/` goes to the find line on this screen; a screen without one opens Tasks with it.
          e.preventDefault();
          if (ui.itemFind.current?.()) break;   // an open item's page: the line finds inside it (components/ItemFind.tsx)
          const box = document.querySelector<HTMLInputElement>("input[data-filter-input]");
          if (box && box.offsetParent) box.focus(); else ui.focusSearch();
        } break;
        case "?": e.preventDefault(); ui.setHelp(true); break;
        // the panels (docs/design-declutter.md): `[` folds the sidebar (hides the tablet's rail), `]` hides the open item's pane
        case "[": if (ui.layout !== "phone") { e.preventDefault(); setSidebarFolded(store, ui.layout, !sidebarFolded(store, ui.layout)); } break;
        case "]": {
          const r = ui.route, pt = r.params.get(PANE_PARAM);
          const item = r.task ? `t:${r.task}` : pt ? `p:${pt}` : null;
          if (ui.layout === "desktop" && item) { e.preventDefault(); setDetailHidden(detailHidden() === item ? null : item); }
        } break;
        // `\` hides the list beside the open item, so the item (a chat) takes the width (todo hjw1); again brings it back
        case "\\": {
          const r = ui.route;
          if (ui.layout === "desktop" && (r.task || r.params.get(PANE_PARAM))) { e.preventDefault(); setListHidden(!listHidden()); }
        } break;
        // `i` hides or shows the open task's "Time and files" side panel (todo tr0s; components/SidePanel.tsx)
        case "i": if (ui.route.task && document.querySelector("[data-testid=detail-side]")) { e.preventDefault(); toggleSidePanel(); } break;
        case "h": hideKey(); break;
        case "f": paneKey("full"); break;
        case "o": paneKey("popout"); break;
        case "y": paneKey("link"); break;
        case "!": e.preventDefault(); ui.setReport(true); break;
        case "g": g.current = e.timeStamp; break;
        case "Escape":
          if (ui.solo === "full") paneActions(paneRef(false), { ui, store }).toggleFull();   // leave full screen first
          else if (ui.selected.size) ui.clearSelect();
          else if (ui.route.task) ui.open(null);
          else if (ui.route.params.has("pt")) { const p = Object.fromEntries(ui.route.params); delete p.pt; go(ui.route.screen, null, p); } // a Pebble ticket in the pane
          break;
      }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);
}
