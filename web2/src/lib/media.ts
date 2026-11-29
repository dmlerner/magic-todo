import { useEffect, useState } from "react";

/** phone < 768 <= tablet < 1200 <= desktop */
export type Layout = "phone" | "tablet" | "desktop";

function current(): Layout {
  const w = window.innerWidth;
  return w < 768 ? "phone" : w < 1200 ? "tablet" : "desktop";
}

export function useLayout(): Layout {
  const [l, setL] = useState(current);
  useEffect(() => {
    const on = () => setL(current());
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return l;
}

/** Date.now(), re-rendering every `ms` while `on` (live clocks: a running job's elapsed time). */
export function useTicker(ms: number, on = true): number {
  const [t, setT] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    setT(Date.now());
    const h = setInterval(() => setT(Date.now()), ms);
    return () => clearInterval(h);
  }, [ms, on]);
  return t;
}

export function useInnerWidth(): number {
  const [w, setW] = useState(() => window.innerWidth);
  useEffect(() => {
    const on = () => setW(window.innerWidth);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return w;
}
