// d/todo/<text>: the app opened at /<text> saves <text> as a task, as the Add box would (todo ntes).
// launch.ts took the path from the address before React rendered (lib/pathadd.ts), so a reload or Back
// can't add it twice. Typed terms work as in the box (list:house, #tag, p:high, due:fri, every:3w).
// It goes to Claude or not as Enter in the box would (lib/sendkind.ts pathKind, todo fe5d).
import { useEffect } from "react";
import { LAUNCH } from "@/launch";
import { useStore } from "@/data/store";
import { listValue } from "@/data/lists";
import { dayOf } from "@/lib/dates";
import { filingOf, typedTerms } from "@/lib/filing";
import { pathKind } from "@/lib/sendkind";

/** Chrome can prerender a page from the address bar before Enter: nothing is saved until it is shown. */
function shown(): Promise<void> {
  const d = document as Document & { prerendering?: boolean };
  if (!d.prerendering) return Promise.resolve();
  return new Promise((ok) => d.addEventListener("prerenderingchange", () => ok(), { once: true }));
}

export function usePathAdd() {
  const { capture, announceAdded, notify, now } = useStore();
  useEffect(() => {
    const raw = LAUNCH.add;
    if (!raw) return;
    LAUNCH.add = null;   // once: StrictMode runs effects twice
    void (async () => {
      await shown();
      const parsed = typedTerms(raw, dayOf(now));
      const f = filingOf(parsed.chips);
      const text = parsed.chips.length ? parsed.text : raw;
      const id = await capture(text.trim() ? text : raw, {
        list: listValue(f.list), tags: f.tags, due: f.due, priority: f.priority ?? undefined, every: f.every, parent: f.parent, typed: raw,
        assignee: pathKind() === "claude" ? "claude" : null,
      });
      if (id) announceAdded(id, text.trim() || raw);
      else notify({ tone: "error", title: "Couldn't add that task", detail: raw });
    })();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
}
