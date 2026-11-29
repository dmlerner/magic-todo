// The ".*" button in the search boxes (todo z83k, lib/regex.ts): on when the query holds a /regex/;
// pressing it turns the words into one /regex/ or back (query.ts toggleRegex). A pattern that doesn't
// compile turns it red, with the reason as its tooltip. Typing "/" does the same without the button.
import type { RefObject } from "react";
import { badRegex, toggleRegex } from "@/lib/query";
import { hasRegex } from "@/lib/regex";
import { cn } from "@/lib/utils";

export function RegexToggle({ q, setQ, input, className }: { q: string; setQ: (q: string) => void; input?: RefObject<HTMLInputElement | null>; className?: string }) {
  const on = hasRegex(q);
  const bad = on ? badRegex(q) : null;
  return (
    <button type="button" data-testid="regex-toggle" aria-pressed={on} aria-label="Regex filter"
      title={bad ? `Bad regex: ${bad}` : on ? "Regex filter is on: /pattern/. Press for plain words" : "Find by regex: /pattern/ (or type /)"}
      onMouseDown={(e) => e.preventDefault()}
      onClick={() => { setQ(toggleRegex(q)); input?.current?.focus(); }}
      className={cn("grid h-7 shrink-0 place-items-center rounded-md px-1.5 font-mono text-[12.5px] font-semibold",
        bad ? "bg-well text-fg-2" : on ? "bg-accent/20 text-accent" : "text-fg-4 hover:text-fg-2", className)}>
      .*
    </button>
  );
}
