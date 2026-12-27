import { useState } from "react";
import { Link } from "react-router-dom";
import type { Topology, TopoEdge, TopoNode } from "@web/api";
import { useCanEdit, useGroupQuery } from "@web/ctx";
import { TopologyView, type Picked } from "@web/Topology";
import { Empty, ErrorNote, Loading, Note, Page } from "@web/ui";

/** Adds the WireGuard sites as nodes. Only recorded facts are drawn: which device is reached through which tunnel. */
export function withTunnels(t: Topology, sites: { id: number; name: string }[], peers: { site_id: number; status: string }[], devices: { id: number; site_id: number | null }[]): Topology {
  const nodes: TopoNode[] = [], edges: TopoEdge[] = [], shown = new Set(t.nodes.map((n) => n.data.device_id));
  const left = Math.min(0, ...t.nodes.map((n) => n.x)) - 350;
  sites.forEach((s, i) => {
    const own = peers.filter((p) => p.site_id === s.id).map((p) => p.status), use = devices.filter((d) => d.site_id === s.id && shown.has(d.id));
    const status = own.includes("HEALTHY") ? "HEALTHY" : own.includes("DOWN") ? "DOWN" : "UNKNOWN";
    nodes.push({ id: `w${s.id}`, x: left, y: i * 130, data: { kind: "tunnel", label: `${s.name} (WireGuard)`, status, verification: own.includes("HEALTHY") ? "VERIFIED" : "LEARNED", evidence: own.length ? "State of the peers of this site, read from the server's own tunnel" : "No peer is recorded for this site" } });
    for (const d of use) edges.push({ id: `w${s.id}-${d.id}`, source: `w${s.id}`, target: `d${d.id}`, path: "neighbor", relation: "link", verification: "LEARNED", evidence: "Recorded: the server reaches this device through the tunnel" });
  });
  return { ...t, nodes: [...t.nodes, ...nodes], edges: [...t.edges, ...edges] };
}

export function Map() {
  const locs = useGroupQuery("/locations"), sites = useGroupQuery<{ id: number; name: string }[]>("/wireguard/sites"), peers = useGroupQuery<{ site_id: number; status: string }[]>("/wireguard/peers"), devices = useGroupQuery<{ id: number; site_id: number | null }[]>("/devices"), clients = useGroupQuery("/clients"), edit = useCanEdit();
  const [loc, setLoc] = useState(""), [q, setQ] = useState(""), [show, setShow] = useState<"both" | "primary" | "backup">("both"), [wg, setWg] = useState(false), [pick, setPick] = useState<Picked>({});
  const t = useGroupQuery<Topology>(`/topology${loc ? `?location_id=${loc}` : ""}`, { refetch: 60_000 });
  const data = t.data && wg ? withTunnels(t.data, sites.data ?? [], peers.data ?? [], devices.data ?? []) : t.data;
  const users = [...new Set([...(pick.edge?.primary_clients ?? []), ...(pick.edge?.backup_clients ?? [])])];
  return (
    <Page title="Topology" intro="Drawn only from recorded paths and from neighbours that the devices report. Solid blue is primary, dashed orange is backup.">
      <div className="flex flex-wrap items-center gap-3">
        <input className="input max-w-xs" type="search" aria-label="Find a device" placeholder="Find a device" value={q} onChange={(e) => setQ(e.target.value)} />
        <select className="input max-w-52" aria-label="Site" value={loc} onChange={(e) => { setLoc(e.target.value); setPick({}); }}><option value="">All sites</option>{locs.data?.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</select>
        <select className="input max-w-52" aria-label="Paths" value={show} onChange={(e) => setShow(e.target.value as typeof show)}><option value="both">All links</option><option value="primary">Used by primary paths</option><option value="backup">Used by backup paths</option></select>
        <label className="flex items-center gap-2"><input type="checkbox" checked={wg} onChange={(e) => setWg(e.target.checked)} />Show WireGuard sites</label>
      </div>
      <ErrorNote error={t.error} />
      {t.isPending ? <Loading /> : !data?.nodes.length ? <Empty>There are no devices to draw yet.</Empty> : <TopologyView data={data} search={q} show={show} height={560} wheel onPick={setPick} />}
      {pick.node?.data.device_id && <p><Link className="underline" to={`/devices/${pick.node.data.device_id}`}>Open {pick.node.data.label}</Link>, with its interfaces, addresses and VLANs</p>}
      {pick.edge && <section className="panel p-4"><h2>Is this link wrong?</h2>
        {users.length ? <><p className="text-muted">It comes from the recorded paths of these customers. Change the path there, and the picture follows.</p><ul className="mt-2 flex flex-wrap gap-3">{users.map((u) => { const c = clients.data?.find((x) => x.name === u); return <li key={u}>{c ? <Link className="underline" to={`/clients/${c.id}`}>{edit ? `Correct the path of ${u}` : `Open ${u}`}</Link> : u}</li>; })}</ul></>
          : pick.edge.id.startsWith("w") ? <p className="text-muted">It comes from the device record. Open the device and change the field "Reached through WireGuard site".</p> : <p className="text-muted">A device reported this neighbour itself (LLDP, CDP or MNDP), so it cannot be changed here.</p>}</section>}
      {!!t.data?.unknown_segments && <Note tone="warn">{t.data.unknown_segments} path segments touch an unknown hop, so they are not drawn here. Open the customer to see where the gap is.</Note>}
    </Page>
  );
}
