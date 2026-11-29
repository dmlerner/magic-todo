// The hook behind the tab's title (rules in ./tabtitle.ts): every mounted claim, and document.title kept to the winner.
import { useEffect } from "react";
import { SCREEN, titleOf, type Claim } from "./tabtitle";

const claims = new Map<symbol, Claim>();
let seq = 0;

const apply = () => { document.title = titleOf(claims.values()); };

/** Claim the tab's title while mounted. A null or empty name claims nothing (the item is still loading). */
export function useTabTitle(name: string | null | undefined, rank: number = SCREEN) {
  useEffect(() => {
    if (!name) return;
    const key = Symbol("tab-title");
    claims.set(key, { name, rank, n: ++seq });
    apply();
    return () => { claims.delete(key); apply(); };
  }, [name, rank]);
}
