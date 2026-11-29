// Find inside the open item (docs/design-skimmable-output.md 2.3, UI 13b). The line of a list (FindLine),
// pointed at one item's frame: matches are highlighted (the CSS Custom Highlight API, so React's DOM is
// never touched), every fold that holds one opens (Thread's useFold reads FindCtx), the count reads
// "n of m", Enter / the arrows go to the next, and `part:` `from:` `has:file` narrow the conversation
// (lib/itemfind.ts). Per view of the page: not remembered, and not in the address.
import { createContext, useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { FindLine } from "@/components/FindLine";
import { holds, parseItemFind, type ItemFind } from "@/lib/itemfind";
import { regexSpans } from "@/lib/regex";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";

/** The line's reading of what is typed, or null while no find is open. */
export const FindCtx = createContext<ItemFind | null>(null);

type HighlightApi = { highlights?: Map<string, unknown> };
const api = () => (typeof CSS !== "undefined" ? (CSS as unknown as HighlightApi).highlights : undefined);
const HL = () => (globalThis as unknown as { Highlight?: new (...r: Range[]) => unknown }).Highlight;

/** True when text in a fold that is closed (its summary is still shown): not on screen, not counted. */
function hidden(n: Node, root: Element): boolean {
  for (let e = n.parentElement; e && e !== root; e = e.parentElement) {
    if (e instanceof HTMLDetailsElement && !e.open) {
      const s = e.querySelector(":scope > summary");
      if (!s || !s.contains(n)) return true;
    }
  }
  return false;
}

function collect(root: Element, re: RegExp): Range[] {
  const out: Range[] = [];
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    const t = n.nodeValue ?? "";
    if (!t.trim() || hidden(n, root)) continue;
    for (const [a, b] of regexSpans(re, t, 500)) {
      const r = document.createRange();
      r.setStart(n, a);
      r.setEnd(n, b);
      out.push(r);
    }
  }
  return out;
}

/** Highlights `f`'s matches under `root` and tracks which one is current. */
export function useItemFind(root: RefObject<HTMLElement | null>, f: ItemFind | null) {
  const [state, setState] = useState({ count: 0, index: 0 });
  const ranges = useRef<Range[]>([]);
  const idx = useRef(0);
  const since = useRef(0);   // when the pattern last changed: the first matches are scrolled to for a moment
  const fr = useRef(f);
  fr.current = f;
  const key = f?.re ? `${f.re.source}/${f.re.flags}` : "";

  const paint = useCallback(() => {
    const h = api(), H = HL();
    if (!h || !H) return;
    const rs = ranges.current;
    if (rs.length) h.set("find", new H(...rs)); else h.delete("find");
    if (rs[idx.current]) h.set("find-cur", new H(rs[idx.current])); else h.delete("find-cur");
  }, []);
  const reveal = () => ranges.current[idx.current]?.startContainer.parentElement?.scrollIntoView({ block: "center", behavior: "auto" });

  const refresh = useCallback(() => {
    const el = root.current, re = fr.current?.re;
    const rs = el && re ? collect(el, re) : [];
    ranges.current = rs;
    idx.current = Math.min(idx.current, Math.max(rs.length - 1, 0));
    paint();
    setState((s) => (s.count === rs.length && s.index === idx.current ? s : { count: rs.length, index: idx.current }));
    if (rs.length && Date.now() - since.current < 600) reveal();
  }, [root, paint]);

  useEffect(() => {
    idx.current = 0;
    since.current = Date.now();
    refresh();
    const el = root.current;
    if (!el || !key) return;
    let t: ReturnType<typeof setTimeout> | undefined;
    const mo = new MutationObserver(() => { clearTimeout(t); t = setTimeout(refresh, 60); });
    mo.observe(el, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["open"] });
    return () => { mo.disconnect(); clearTimeout(t); };
  }, [key, root, refresh]);
  useEffect(() => () => { api()?.delete("find"); api()?.delete("find-cur"); }, []);
  useEffect(() => { if (!key) { ranges.current = []; paint(); setState({ count: 0, index: 0 }); } }, [key, paint]);

  const move = useCallback((dir: 1 | -1) => {
    const n = ranges.current.length;
    if (!n) return;
    idx.current = (idx.current + dir + n) % n;
    since.current = 0;
    paint();
    setState({ count: n, index: idx.current });
    reveal();
  }, [paint]);
  return { ...state, move };
}

/** The page's find: its state, the keys that open it, the reading of the line, and the bar to draw. */
export function useItemFindPage(id: string, scroller: RefObject<HTMLElement | null>, page: boolean) {
  const ui = useUI();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const input = useRef<HTMLInputElement | null>(null);
  useEffect(() => { setOpen(false); setQ(""); }, [id]);
  const f = useMemo(() => (open && q.trim() ? parseItemFind(q) : null), [open, q]);
  const hit = useItemFind(scroller, f);
  const show = useCallback(() => { setOpen(true); requestAnimationFrame(() => input.current?.focus()); }, []);
  // On a page the list is out of sight, so `/` is this line's; beside the list (a pane) `/` stays the list's.
  useEffect(() => {
    if (!page) return;
    ui.itemFind.current = () => { show(); return true; };
    return () => { ui.itemFind.current = null; };
  }, [page, show, ui.itemFind]);
  const bar = open ? (
    <div className="shrink-0 border-b border-line bg-canvas px-3 py-2" data-testid="item-find"
      onKeyDown={(e) => { if (e.key === "Escape" && !q) { e.stopPropagation(); setOpen(false); } }}>
      <div className="mx-auto max-w-(--page-max)">
        <FindLine q={q} setQ={(v) => setQ(v)} terms={false} chip="Find in this" label="Find in this item" testid="item-find-line" inputRef={input}
          placeholder="words, part:you, from:claude, has:file"
          count={f?.error ? "bad pattern" : f?.re ? `${hit.count ? hit.index + 1 : 0} of ${hit.count}` : undefined}
          onMove={hit.move} onOpen={() => { hit.move(1); return true; }} className={cn(f?.error && "[&_label]:border-late/50")} />
      </div>
    </div>
  ) : null;
  return { f, bar, show, hit };
}

export { holds };
