import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { when, type Row, type Tx } from "@web/api";
import { useApp, useGroupQuery } from "@web/ctx";
import { Empty, ErrorNote, Note, Page, PathTag, Severity, State } from "@web/ui";
import { useSync } from "../sync";
import { CATEGORY, type Backup } from "./Backups";

type Overview = { devices: Record<string, number>; paths: Record<string, number>; tunnels: Record<string, number>; alerts: Record<string, number>; attention: Tx[]; last_check: string | null; monitor: { running: boolean; last_seen: string | null } };
type Q = { data?: unknown; error: unknown; isPending: boolean };

/** A number from the server, or the reason why there is none. Never a zero in place of a missing answer. */
function Fact({ name, to, q, children }: { name: string; to?: string; q: Q; children: () => ReactNode }) {
  return <div className="min-w-0 px-4 py-3"><dt className="text-[13px] text-muted">{to ? <Link to={to} className="hover:underline">{name}</Link> : name}</dt>
    <dd className="text-[20px] leading-tight font-semibold">{q.data !== undefined ? children() : q.isPending && !q.error ? <span className="text-[14px] font-normal text-muted">Loading…</span> : <span className="text-[14px] font-normal text-stale">Not available</span>}</dd></div>;
}
const small = (t: ReactNode) => <span className="block text-[13px] font-normal text-muted">{t}</span>;

export function Dashboard() {
  const { group, user } = useApp(), s = useSync();
  const o = useGroupQuery<Overview>("/monitoring/overview", { refetch: 30_000 }), sites = useGroupQuery("/locations"), dev = useGroupQuery("/devices"), ifs = useGroupQuery("/interfaces"), tx = useGroupQuery<Tx[]>("/transmissions"), inc = useGroupQuery<Row[]>("/incidents"), bk = useGroupQuery<Backup[]>("/backup-intelligence"), miss = useGroupQuery<{ name: string; client_id?: number; device_id?: number; missing: string[] }[]>("/missing-information");
  const n = (st: string) => dev.data?.filter((d) => d.status === st).length ?? 0, kinds = (k: "primary" | "backup") => tx.data?.filter((t) => t.paths[k]) ?? [];
  const measured = ifs.data?.filter((i) => i.oper_up !== null) ?? [], recent = inc.data?.slice(0, 5) ?? [], alerts = Object.values(o.data?.alerts ?? {}).reduce((a, b) => a + b, 0);
  const rest = (dev.data?.length ?? 0) - n("HEALTHY") - n("DOWN");
  return (
    <Page title={user.tenant ?? group!.name} intro={`Network ${group!.name}. ${s.last ? `Synchronised ${when(s.last.toISOString())}.` : "Not synchronised yet."} ${o.data?.last_check ? `Last monitoring check ${when(o.data.last_check)}.` : o.data ? "Nothing has been checked yet." : ""}`}>
      <ErrorNote error={o.error} />
      {o.data && !o.data.monitor.running && <Note tone="error">Monitoring is not running on the server{o.data.monitor.last_seen ? ` since ${when(o.data.monitor.last_seen)}` : ""}, so every status here may be out of date. Tell the administrator.</Note>}
      <dl className="panel grid grid-cols-2 gap-y-1 py-1 md:grid-cols-4">
        <Fact name="Connection" q={{ data: true, error: null, isPending: false }}>{() => s.online ? <span className="text-live">Connected</span> : <span className="text-down">Offline</span>}</Fact>
        <Fact name="Network sites" to="/sites" q={sites}>{() => sites.data!.length}</Fact>
        <Fact name="Devices" to="/devices" q={dev}>{() => <>{dev.data!.length}{small(<>{n("HEALTHY")} online, {n("DOWN")} offline{rest > 0 && `, ${rest} not known`}</>)}</>}</Fact>
        <Fact name="Active interfaces" to="/interfaces" q={ifs}>{() => measured.length ? <>{measured.filter((i) => i.oper_up).length}{small(`of ${measured.length} that were read`)}</> : <span className="text-[14px] font-normal text-muted">Not measured yet</span>}</Fact>
        {(["primary", "backup"] as const).map((k) => <Fact key={k} name={k === "primary" ? "Primary links" : "Backup links"} to="/backup" q={tx}>{() => <>{kinds(k).length}{small(`${kinds(k).filter((t) => t.paths[k]!.status === "HEALTHY").length} healthy, ${kinds(k).filter((t) => t.paths[k]!.status === "DOWN").length} down`)}</>}</Fact>)}
        <Fact name="Active alerts" to="/alerts" q={o}>{() => <>{alerts}{alerts > 0 && small(Object.entries(o.data!.alerts).map(([k, v]) => `${v} ${k}`).join(", "))}</>}</Fact>
        <Fact name="WireGuard tunnels" to="/wireguard" q={o}>{() => { const t = Object.values(o.data!.tunnels).reduce((a, b) => a + b, 0); return <>{t}{t > 0 && small(`${o.data!.tunnels.HEALTHY ?? 0} up, ${o.data!.tunnels.DOWN ?? 0} down`)}</>; }}</Fact>
      </dl>
      <section className="flex flex-col gap-3"><h2>Needs attention</h2>
        {o.data?.attention.length ? <ul className="panel divide-y divide-line">{o.data.attention.map((c) => <li key={c.id} className="grid gap-x-6 gap-y-2 px-4 py-3 md:grid-cols-[1.4fr_1fr_1fr]">
          <div><Link to={`/backup?t=${c.id}`} className="font-semibold hover:underline">{c.client}{c.name !== "Main" && ` (${c.name})`}</Link><p className="flex flex-wrap items-center gap-2">{c.assessment.headline}{c.assessment.severity !== "none" && <Severity value={c.assessment.severity} />}</p></div>
          {(["primary", "backup"] as const).map((k) => { const p = c.paths[k]; return <div key={k}><span className="flex flex-wrap gap-x-3"><PathTag kind={k} />{p ? <State value={p.status} /> : <span className="text-muted">Not recorded</span>}</span>{p?.failed_at && <p className="text-[13px] text-muted">At {p.failed_at}</p>}</div>; })}</li>)}</ul>
          : o.data && <Empty>{o.data.paths.HEALTHY ? "No monitored path has a problem." : "No path has a confirmed status yet. The server has to read the devices on a path before it can judge it."}</Empty>}</section>
      <div className="grid gap-4 lg:grid-cols-3">
        <section className="panel p-4"><h2><Link to="/backup" className="hover:underline">Backup coverage</Link></h2>
          {bk.data?.length ? <dl className="mt-2 flex flex-col gap-1">{(["none", "suggested", "configured", "verified"] as const).map((k) => <div key={k} className="flex justify-between gap-4"><dt>{CATEGORY[k][0]}</dt><dd className="font-mono">{bk.data!.filter((b) => b.category === k).length}</dd></div>)}</dl> : <p className="mt-2 text-muted">{bk.error ? "Not available" : bk.data ? "No path is recorded yet." : "Loading…"}</p>}</section>
        <section className="panel p-4"><h2><Link to="/incidents" className="hover:underline">Recent incidents</Link></h2>
          {recent.length ? <ul className="mt-2 flex flex-col gap-1">{recent.map((i) => <li key={i.id}>{i.title} <Severity value={i.severity} /><span className="block text-[13px] text-muted">{when(i.occurred_at)}, {i.status}</span></li>)}</ul> : <p className="mt-2 text-muted">{inc.error ? "Not available" : inc.data ? "No incidents reported." : "Loading…"}</p>}</section>
        <section className="panel p-4"><h2>Missing information</h2>
          {miss.data?.length ? <ul className="mt-2 flex flex-col gap-1">{miss.data.slice(0, 5).map((m, i) => <li key={i}>{m.client_id ? <Link className="font-medium hover:underline" to={`/clients/${m.client_id}`}>{m.name}</Link> : m.device_id ? <Link className="font-medium hover:underline" to={`/devices/${m.device_id}`}>{m.name}</Link> : m.name}<span className="block text-[13px] text-muted">{m.missing.slice(0, 3).join(", ")}{m.missing.length > 3 && ` and ${m.missing.length - 3} more`}</span></li>)}</ul> : <p className="mt-2 text-muted">{miss.error ? "Not available" : miss.data ? "The records are complete." : "Loading…"}</p>}
          {(miss.data?.length ?? 0) > 5 && <p className="mt-2 text-[13px] text-muted">and {miss.data!.length - 5} more records</p>}</section>
      </div>
    </Page>
  );
}
