import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, when, type Row, type Tx } from "../api";
import { useApp, useGroupQuery } from "../ctx";
import { Empty, ErrorNote, Loading, Note, Page, PathTag, Severity, State } from "../ui";

type Overview = { devices: Record<string, number>; paths: Record<string, number>; tunnels: Record<string, number>; records: Record<string, number>; last_check: string | null;
  alerts: Record<string, number>; failover: Record<string, number>; attention: Tx[] };
type Sys = { ai: { running: boolean; installed: boolean; model: string }; voice: { installed: boolean; model: string } };

function Counts({ title, data, order, to }: { title: string; data: Record<string, number>; order: string[]; to: string }) {
  const total = Object.values(data).reduce((a, b) => a + b, 0);
  return (
    <section className="min-w-0 px-4 py-4">
      <h2><Link to={to} className="hover:underline">{title}</Link> <span className="font-normal text-muted">{total}</span></h2>
      {total ? <dl className="mt-2 flex flex-col gap-1">{order.filter((k) => data[k]).map((k) => <div key={k} className="flex justify-between gap-4"><dt><State value={k} /></dt><dd className="font-mono">{data[k]}</dd></div>)}</dl>
        : <p className="mt-2 text-muted">None recorded</p>}
    </section>
  );
}

export function Dashboard() {
  const { group, user } = useApp();
  const o = useGroupQuery<Overview>("/monitoring/overview", { refetch: 30_000 });
  const sys = useQuery({ queryKey: ["sys"], queryFn: () => api<Sys>("/system/status"), refetchInterval: 60_000 });
  const rem = useGroupQuery<Row[]>("/reminders"), inc = useGroupQuery<Row[]>("/incidents"), miss = useGroupQuery<{ name: string; client_id?: number; device_id?: number; missing: string[] }[]>("/missing-information");
  const due = rem.data?.filter((r) => r.status === "due") ?? [], openInc = inc.data?.filter((i) => i.status !== "resolved") ?? [];
  const live = ["DOWN", "DEGRADED", "STALE", "UNKNOWN", "UNVERIFIED", "HEALTHY"];
  return (
    <Page title={group!.name} intro={o.data?.last_check ? `Last monitoring check ${when(o.data.last_check)}` : "Nothing has been checked yet"}>
      <ErrorNote error={o.error} />
      {sys.data && !sys.data.ai.installed && <Note tone="warn">{sys.data.ai.running ? `The AI model ${sys.data.ai.model} is not installed.` : "The AI service is not running."} Questions and voice extraction are limited; everything else works. {user.role === "admin" && <>On the server, run <code className="font-mono">sudo uplinko-agent models</code>.</>}</Note>}
      {!group!.authorized_networks.length && <Note tone="warn">No management addresses are approved for this network, so no device will be contacted. {user.tenant_id !== null ? "Enter your management addresses" : "Add them"} under <Link className="underline" to="/groups">Networks</Link>{user.tenant_id !== null && "; the administrator then approves them"}.</Note>}
      {o.isPending ? <Loading /> : o.data && (
        <>
          <section className="flex flex-col gap-3">
            <h2>Needs attention{!!Object.keys(o.data.alerts).length && <Link to="/alerts" className="ml-3 font-normal underline">{Object.values(o.data.alerts).reduce((a, b) => a + b, 0)} open alerts</Link>}</h2>
            {o.data.attention.length ? (
              <ul className="panel divide-y divide-line">
                {o.data.attention.map((c) => (
                  <li key={c.id} className="grid gap-x-6 gap-y-2 px-4 py-3 md:grid-cols-[1.4fr_1fr_1fr]">
                    <div><Link to={`/clients/${c.client_id}?t=${c.id}`} className="font-semibold hover:underline">{c.client}{c.name !== "Main" && ` (${c.name})`}</Link>
                      <p className="flex flex-wrap items-center gap-2">{c.assessment.headline}{c.assessment.severity !== "none" && <Severity value={c.assessment.severity} />}</p></div>
                    {(["primary", "backup"] as const).map((k) => { const p = c.paths[k]; return <div key={k}><span className="flex flex-wrap gap-x-3"><PathTag kind={k} />{p ? <State value={p.status} /> : <span className="text-muted">Not recorded</span>}</span>
                      {p?.failed_at && <p className="text-[13px] text-muted">At {p.failed_at}</p>}</div>; })}
                  </li>
                ))}
              </ul>
            ) : <Empty>{o.data.paths.HEALTHY ? "No monitored path has a problem." : "No path has a confirmed status yet. Add read-only access to the devices on a path to start checking it."}</Empty>}
          </section>
          {(due.length > 0 || openInc.length > 0 || !!miss.data?.length) && <div className="grid gap-4 lg:grid-cols-3">
            {due.length > 0 && <section className="panel p-4"><h2><Link to="/reminders" className="hover:underline">Reminders due</Link></h2><ul className="mt-2 flex flex-col gap-1">{due.slice(0, 5).map((r) => <li key={r.id}>{r.title} <span className="text-muted">since {when(r.due_at)}</span></li>)}</ul></section>}
            {openInc.length > 0 && <section className="panel p-4"><h2><Link to="/incidents" className="hover:underline">Open incidents</Link></h2><ul className="mt-2 flex flex-col gap-1">{openInc.slice(0, 5).map((i) => <li key={i.id}>{i.title} <Severity value={i.severity} /></li>)}</ul></section>}
            {!!miss.data?.length && <section className="panel p-4"><h2>Missing information</h2><ul className="mt-2 flex flex-col gap-1">{miss.data.slice(0, 5).map((m, i) => <li key={i}>{m.client_id ? <Link className="font-medium hover:underline" to={`/clients/${m.client_id}`}>{m.name}</Link> : m.device_id ? <Link className="font-medium hover:underline" to={`/devices/${m.device_id}`}>{m.name}</Link> : m.name}<span className="block text-[13px] text-muted">{m.missing.slice(0, 3).join(", ")}{m.missing.length > 3 && ` and ${m.missing.length - 3} more`}</span></li>)}</ul>{miss.data.length > 5 && <p className="mt-2 text-[13px] text-muted">and {miss.data.length - 5} more records</p>}</section>}
          </div>}
          <div className="panel grid divide-y divide-line sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x">
            <Counts title="Paths" data={o.data.paths} order={live} to="/clients" />
            <Counts title="Devices" data={o.data.devices} order={live} to="/devices" />
            <Counts title="Tunnels" data={o.data.tunnels} order={live} to="/wireguard" />
            <Counts title="Records" data={o.data.records} order={["UNVERIFIED", "LEARNED", "VERIFIED"]} to="/clients" />
          </div>
        </>
      )}
    </Page>
  );
}
