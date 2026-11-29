// The pace card's graph (todo vffj): this week's used % over time against an even pace, the 90% reserve and
// where this week's average pace carries it by the reset. Data: `usage.history` (magictodo/usage.py history()).
import { useEffect, useRef, useState } from "react";
import type { Usage, UsageStatus } from "@/data/types";
import { atLabel, graphModel, WEEK_H } from "@/lib/usagegraph";
const STROKE: Record<UsageStatus, string> = {
  ok: "var(--color-accent)", close: "var(--color-today)", over: "var(--color-late)", blocked: "var(--color-late)", unknown: "var(--color-fg-4)",
};

const PAD = { l: 38, r: 10, t: 8, b: 18 };
const HEIGHT = 132;

/** Width-tracking SVG line chart; hover/touch shows the reading under the pointer. */
export function UsageGraph({ u, reservePct }: { u: Usage; reservePct?: number | null }) {
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(320);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(200, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const m = graphModel(u, reservePct ?? 90);
  if (!m) return null;
  const iw = w - PAD.l - PAD.r, ih = HEIGHT - PAD.t - PAD.b;
  const x = (h: number) => PAD.l + (h / WEEK_H) * iw;
  const y = (v: number) => PAD.t + (1 - v / 100) * ih;
  const line = m.points.map(([h, v], i) => `${i ? "L" : "M"}${x(h).toFixed(1)},${y(v).toFixed(1)}`).join("");
  const area = `${line}L${x(m.points[m.points.length - 1][0]).toFixed(1)},${y(0)}L${x(m.points[0][0]).toFixed(1)},${y(0)}Z`;
  const color = STROKE[u.status];
  const last = m.points[m.points.length - 1];
  const hp = hover == null ? null : m.points.reduce((a, p) => (Math.abs(p[0] - hover) < Math.abs(a[0] - hover) ? p : a));
  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const h = ((e.clientX - r.left - PAD.l) / iw) * WEEK_H;
    setHover(h < -6 || h > m.nowH + 6 ? null : Math.max(0, h));
  };
  const summary = `Used ${Math.round(last[1])}% of the week's quota by ${atLabel(m.start, last[0])}; an even pace would be ${Math.round((last[0] / WEEK_H) * 100)}%.`;
  return (
    <div ref={box} data-testid="usage-graph" className="relative select-none">
      <svg width={w} height={HEIGHT} role="img" aria-label={`This week's Claude usage over time. ${summary}`}
        onPointerMove={onMove} onPointerDown={onMove} onPointerLeave={() => setHover(null)} className="block touch-pan-y">
        {/* recessive grid: 0 / 50 / 100 %, and each day */}
        {[0, 50, 100].map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={w - PAD.r} y1={y(v)} y2={y(v)} stroke="var(--color-line-strong)" strokeWidth={1} />
            <text x={PAD.l - 6} y={y(v) + 3.5} textAnchor="end" fontSize={10} fill="var(--color-fg-3)" className="tnum">{v}%</text>
          </g>
        ))}
        {m.days.map((d) => (
          <g key={d.h}>
            {d.h < WEEK_H && <line x1={x(d.h)} x2={x(d.h)} y1={PAD.t} y2={y(0)} stroke="var(--color-line)" strokeWidth={1} />}
            <text x={x(d.mid)} y={HEIGHT - 4} textAnchor="middle" fontSize={10} fill="var(--color-fg-3)">{d.label}</text>
          </g>
        ))}
        {m.reserve != null && (
          <g>
            <line x1={PAD.l} x2={w - PAD.r} y1={y(m.reserve)} y2={y(m.reserve)} stroke="var(--color-fg-4)" strokeWidth={1} strokeDasharray="2 3" />
            <text x={PAD.l + 3} y={y(m.reserve) + 11} fontSize={9.5} fill="var(--color-fg-3)">{m.reserve}% reserve</text>
          </g>
        )}
        {/* even pace: 0% at the start, 100% at the reset */}
        <line x1={x(0)} y1={y(0)} x2={x(WEEK_H)} y2={y(100)} stroke="var(--color-fg-3)" strokeWidth={1.25} strokeDasharray="4 4" />
        <text x={x(WEEK_H) - 4} y={y(100) + 22} textAnchor="end" fontSize={9.5} fill="var(--color-fg-3)">even pace</text>
        <path d={area} fill={color} fillOpacity={0.12} />
        {m.projection && (
          <line x1={x(m.projection[0][0])} y1={y(m.projection[0][1])} x2={x(m.projection[1][0])} y2={y(m.projection[1][1])}
            stroke={color} strokeOpacity={0.6} strokeWidth={1.5} strokeDasharray="3 3" />
        )}
        <path d={line} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        <circle cx={x(last[0])} cy={y(last[1])} r={4} fill={color} stroke="var(--color-raised)" strokeWidth={2} />
        {hp && (
          <g>
            <line x1={x(hp[0])} x2={x(hp[0])} y1={PAD.t} y2={y(0)} stroke="var(--color-fg-3)" strokeWidth={1} />
            <circle cx={x(hp[0])} cy={y(hp[1])} r={4} fill={color} stroke="var(--color-raised)" strokeWidth={2} />
          </g>
        )}
      </svg>
      {hp && (
        <div data-testid="usage-graph-tip" className="pointer-events-none absolute top-0 rounded-md border border-line bg-overlay px-2 py-1 text-[11.5px] leading-4 text-fg-2 shadow"
          style={{ left: Math.min(w - 150, Math.max(0, x(hp[0]) + 8)) }}>
          <div className="text-fg">{atLabel(m.start, hp[0])}</div>
          <div className="tnum">{hp[1].toFixed(hp[1] < 10 ? 1 : 0)}% used, even pace {Math.round((hp[0] / WEEK_H) * 100)}%</div>
        </div>
      )}
    </div>
  );
}
