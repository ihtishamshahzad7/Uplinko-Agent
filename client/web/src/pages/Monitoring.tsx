import { useState } from "react";
import { when, type Row } from "../api";
import { useGroupQuery } from "../ctx";
import { Empty, ErrorNote, Loading, Page, Scroll, State } from "../ui";

const CHECK: Record<string, string> = { management: "Management access", interface: "Interface", wireguard_handshake: "WireGuard handshake", primary_path: "Primary path", backup_path: "Backup path", lan_reachability: "End-to-end test", librenms: "LibreNMS", icmp: "Ping", tcp: "TCP port", http: "HTTP", https: "HTTPS", tls: "TLS certificate", dns: "DNS", ntp: "NTP", certificate: "Certificate" };

function Checks() {
  const q = useGroupQuery("/monitoring/checks", { refetch: 20_000 }), [state, setState] = useState(""), [s, setS] = useState("");
  const rows = q.data?.filter((c) => (!state || c.state === state) && c.target_name.toLowerCase().includes(s.toLowerCase()));
  if (q.isPending) return <Loading />;
  if (!q.data?.length) return <Empty>No checks have run yet. They start when a device has read-only access and continuous monitoring is on.</Empty>;
  return (
    <>
      <div className="flex flex-wrap gap-3"><input className="input max-w-xs" type="search" aria-label="Search" placeholder="Search by name" value={s} onChange={(e) => setS(e.target.value)} />
        <select className="input max-w-44" aria-label="State" value={state} onChange={(e) => setState(e.target.value)}><option value="">All states</option><option value="DOWN">Down</option><option value="DEGRADED">Degraded</option><option value="HEALTHY">Healthy</option><option value="UNKNOWN">Unknown</option><option value="STALE">Stale</option></select></div>
      <Scroll><table className="tbl"><thead><tr><th>Target</th><th>Check</th><th>State</th><th>Evidence</th><th>Last success</th><th>Last failure</th></tr></thead><tbody>
        {rows?.map((c) => <tr key={c.id}><td className="font-semibold">{c.target_name}</td><td className="whitespace-nowrap">{CHECK[c.check_type] ?? c.check_type}</td><td><State value={c.state} />{c.consecutive_failures > 1 && <span className="block text-[13px] text-muted">{c.consecutive_failures} failures in a row</span>}</td><td className="min-w-64 text-[13px]">{c.evidence}</td><td className="whitespace-nowrap">{when(c.last_success_at)}</td><td className="whitespace-nowrap">{when(c.last_failure_at)}</td></tr>)}
        {!rows?.length && <tr><td colSpan={6} className="text-muted">No check matches these filters.</td></tr>}</tbody></table></Scroll>
    </>
  );
}

function Events() {
  const q = useGroupQuery<Row[]>("/monitoring/events?limit=300", { refetch: 30_000 });
  if (q.isPending) return <Loading />;
  if (q.error) return <ErrorNote error={q.error} />;
  if (!q.data?.length) return <Empty>No state has changed yet.</Empty>;
  return <Scroll><table className="tbl"><thead><tr><th>When</th><th>Target</th><th>Check</th><th>Change</th><th>Evidence</th></tr></thead><tbody>
    {q.data.map((e) => <tr key={e.id}><td className="whitespace-nowrap">{when(e.created_at)}</td><td className="font-semibold">{e.target_name}</td><td className="whitespace-nowrap">{CHECK[e.check_type] ?? e.check_type}</td><td className="whitespace-nowrap"><State value={e.old_state} /> <span className="text-muted">to</span> <State value={e.new_state} />{e.is_recovery && <span className="block text-[13px] text-live">Recovered</span>}</td><td className="min-w-64 text-[13px]">{e.evidence}</td></tr>)}</tbody></table></Scroll>;
}

export const EventsPage = () => <Page title="Event history" intro="Every change of state, with the evidence at that moment."><Events /></Page>;

export const Monitoring = () => <Page title="Live monitoring" intro="Read-only checks of devices, interfaces, tunnels and complete paths. Traffic is never moved between primary and backup."><Checks /></Page>;
