import { useEffect, useId, useRef, useState } from "react";

export type Point = { t: number; [k: string]: number | boolean | null | undefined };
export type Series = { key: string; name: string; color: "var(--series-1)" | "var(--series-2)" };

/** Clean steps for the value axis: 1, 2 or 5 times a power of ten. */
export function ticks(max: number): number[] {
  if (!(max > 0)) return [0, 1];
  const raw = max / 4, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].map((m) => m * p).find((s) => s >= raw)!;
  const n = Math.ceil(max / step - 1e-9);
  return Array.from({ length: n + 1 }, (_, i) => Number((i * step).toPrecision(12)));
}

export function bits(v: number | null | undefined): string {
  if (v == null) return "not known";
  const [d, u] = v >= 1e9 ? [1e9, "Gbit/s"] : v >= 1e6 ? [1e6, "Mbit/s"] : v >= 1e3 ? [1e3, "kbit/s"] : [1, "bit/s"], n = v / d;
  return `${n >= 100 || Number.isInteger(n) ? Math.round(n) : n.toFixed(n >= 10 ? 1 : 2)} ${u}`;
}

const H = 190, L = 74, R = 12, T = 10, B = 24;
const clock = (t: number, wide: boolean) => new Date(t * 1000).toLocaleString("en-GB", wide ? { day: "numeric", month: "short" } : { hour: "2-digit", minute: "2-digit" });

/** Line chart over time with one value axis. A missing period stays a gap; nothing is drawn where nothing was measured. */
export function TimeChart({ title, points, series, step, format }: { title: string; points: Point[]; series: Series[]; step: number; format: (v: number | null | undefined) => string }) {
  const [at, setAt] = useState<number | null>(null), id = useId(), box = useRef<HTMLDivElement>(null), [W, setW] = useState(720);
  useEffect(() => { // drawn at its real width, so that the text keeps its size
    if (!box.current || typeof ResizeObserver === "undefined") return;
    const o = new ResizeObserver(([e]) => setW(Math.max(280, Math.round(e.contentRect.width))));
    o.observe(box.current);
    return () => o.disconnect();
  }, [points.length > 0]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!points.length) return <p className="text-muted">Nothing has been measured in this period.</p>;
  const nums = points.flatMap((p) => series.map((s) => p[s.key])).filter((v): v is number => typeof v === "number");
  const low = Math.min(0, ...nums), axis = ticks(Math.max(0, ...nums)), down = low < 0 ? ticks(-low).slice(1).map((v) => -v).reverse() : [], all = [...down, ...axis];
  const lo = all[0], hi = all.at(-1)!, t0 = points[0].t, t1 = Math.max(points.at(-1)!.t, t0 + step);
  const x = (t: number) => L + ((t - t0) / (t1 - t0)) * (W - L - R), y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const wide = t1 - t0 > 2 * 86400, last = W < 420 ? 2 : 4, marks = Array.from({ length: last + 1 }, (_, i) => t0 + ((t1 - t0) * i) / last);
  const parts = (k: string) => {
    const out: Point[][] = [];
    let before: number | null = null;
    for (const p of points) { if (typeof p[k] !== "number") { before = null; continue; } if (before === null || p.t - before > step * 1.6) out.push([]); out.at(-1)!.push(p); before = p.t; }
    return out;
  };
  const pick = at === null ? null : points[at];
  const move = (clientX: number, box: DOMRect) => {
    const t = t0 + (((clientX - box.left) / box.width) * W - L) / (W - L - R) * (t1 - t0);
    setAt(points.reduce((best, p, i) => (Math.abs(p.t - t) < Math.abs(points[best].t - t) ? i : best), 0));
  };
  return (
    <figure className="flex flex-col gap-1">
      <figcaption id={id} className="flex flex-wrap items-baseline justify-between gap-x-4 font-medium">{title}
        {series.length > 1 && <span className="flex gap-4 text-[13px] font-normal text-muted">{series.map((s) => <span key={s.key} className="inline-flex items-center gap-1.5"><svg width="16" height="3" aria-hidden="true"><path d="M0 1.5h16" stroke={s.color} strokeWidth="3" /></svg>{s.name}</span>)}</span>}</figcaption>
      <div className="relative" ref={box}>
        <svg viewBox={`0 0 ${W} ${H}`} className="block w-full touch-pan-y" role="img" aria-labelledby={id} tabIndex={0} onPointerMove={(e) => move(e.clientX, e.currentTarget.getBoundingClientRect())} onPointerLeave={() => setAt(null)} onBlur={() => setAt(null)}
          onKeyDown={(e) => { const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0; if (d) { e.preventDefault(); setAt((i) => Math.min(points.length - 1, Math.max(0, i === null ? (d > 0 ? 0 : points.length - 1) : i + d))); } }}>
          {all.map((v) => <g key={v}><path d={`M${L} ${y(v)}H${W - R}`} stroke="var(--line)" strokeWidth={v === 0 ? 1.5 : 1} /><text x={L - 8} y={y(v) + 4} textAnchor="end" fontSize="12" fill="var(--muted)">{format(v)}</text></g>)}
          {marks.map((t, i) => <text key={i} x={x(t)} y={H - 6} textAnchor={i === 0 ? "start" : i === last ? "end" : "middle"} fontSize="12" fill="var(--muted)">{clock(t, wide)}</text>)}
          {pick && <path d={`M${x(pick.t)} ${T}V${H - B}`} stroke="var(--muted)" strokeWidth="1" />}
          {series.map((s) => parts(s.key).map((seg, i) => seg.length === 1 ? <circle key={s.key + i} cx={x(seg[0].t)} cy={y(seg[0][s.key] as number)} r="3" fill={s.color} />
            : <path key={s.key + i} d={seg.map((p, n) => `${n ? "L" : "M"}${x(p.t).toFixed(1)} ${y(p[s.key] as number).toFixed(1)}`).join("")} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />))}
          {pick && series.map((s) => typeof pick[s.key] === "number" && <circle key={s.key} cx={x(pick.t)} cy={y(pick[s.key] as number)} r="5" fill={s.color} stroke="var(--surface)" strokeWidth="2" />)}
        </svg>
        {pick && <div role="status" className="panel pointer-events-none absolute top-1 z-10 px-2.5 py-1.5 text-[13px] whitespace-nowrap shadow-sm" style={x(pick.t) > W / 2 ? { right: `${100 - (x(pick.t) / W) * 100 + 1.5}%` } : { left: `${(x(pick.t) / W) * 100 + 1.5}%` }}>
          <span className="block text-muted">{new Date(pick.t * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</span>
          {series.map((s) => <span key={s.key} className="flex items-center gap-1.5"><svg width="10" height="3" aria-hidden="true"><path d="M0 1.5h10" stroke={s.color} strokeWidth="3" /></svg>{series.length > 1 && `${s.name} `}<strong className="font-semibold">{format(pick[s.key] as number | null)}</strong></span>)}</div>}
      </div>
      <details className="text-[13px]"><summary className="text-muted">Values as a table</summary><div className="mt-1 max-h-56 overflow-auto"><table className="tbl"><thead><tr><th>Time</th>{series.map((s) => <th key={s.key}>{s.name}</th>)}</tr></thead><tbody>
        {[...points].reverse().map((p) => <tr key={p.t}><td className="whitespace-nowrap">{new Date(p.t * 1000).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}</td>{series.map((s) => <td key={s.key} className="font-mono">{format(p[s.key] as number | null)}</td>)}</tr>)}</tbody></table></div></details>
    </figure>
  );
}

export const SPANS: [string, string][] = [["6h", "6 hours"], ["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"], ["90d", "90 days"]];
export function SpanPicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return <select className="input max-w-36" aria-label="Period" value={value} onChange={(e) => onChange(e.target.value)}>{SPANS.map(([v, t]) => <option key={v} value={v}>Last {t}</option>)}</select>;
}
