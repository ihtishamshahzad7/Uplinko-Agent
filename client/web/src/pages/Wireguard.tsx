import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api, when, type Row } from "../api";
import { useApp, useCanEdit, useGroupQuery } from "../ctx";
import { custom, RecordForm, saveRecord, type Values } from "../RecordForm";
import { Button, Confirm, Empty, ErrorNote, Loading, Note, Page, Scroll, State } from "../ui";
import { parseWireguard, type WgMeta } from "../wg";

export function Wireguard() {
  const sites = useGroupQuery("/wireguard/sites"), peers = useGroupQuery("/wireguard/peers", { refetch: 30_000 }), locs = useGroupQuery("/locations"), gid = useApp().group!.id, edit = useCanEdit(), qc = useQueryClient();
  const [site, setSite] = useState<Partial<Row> | null>(null), [peer, setPeer] = useState<Partial<Row> | null>(null), [del, setDel] = useState<{ path: string; row: Row } | null>(null), [meta, setMeta] = useState<WgMeta | null>(null), [error, setError] = useState<unknown>();
  const file = useRef<HTMLInputElement>(null);
  const parse = async (f: File) => { setError(undefined); try { setMeta(parseWireguard(await f.text(), f.name)); } catch (e) { setError(e); } };
  const target = sites.data?.[0];
  return (
    <Page title="WireGuard" intro="Sites and peers of this group. A live tunnel means the management connection works, not that client traffic does."
      actions={edit && <><Button onClick={() => file.current?.click()}>Read a .conf file</Button><Button kind="main" onClick={() => setSite({ interface_name: "uplinko0" })}>Add site</Button></>}>
      <input ref={file} type="file" hidden accept=".conf,.txt" aria-label="WireGuard configuration" onChange={(e) => { const f = e.target.files?.[0]; if (f) void parse(f); e.target.value = ""; }} />
      <ErrorNote error={error ?? sites.error ?? peers.error} />
      {meta && (
        <section className="panel flex flex-col gap-3 p-4"><h2>Found in the file</h2>
          <Note tone="ok">The file was read in this browser only. {meta.removedSecrets ? `${meta.removedSecrets} secret key${meta.removedSecrets > 1 ? "s were" : " was"} thrown away and not sent.` : "It contained no secret keys."}</Note>
          <p>Interface <span className="font-mono">{meta.interfaceName || "unnamed"}</span>, address <span className="font-mono">{meta.address || "none"}</span>{meta.listenPort && <>, port <span className="font-mono">{meta.listenPort}</span></>}</p>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => setSite({ interface_name: "uplinko0", name: meta.interfaceName, listen_port: meta.listenPort, tunnel_address: meta.address, endpoint: meta.peers[0]?.endpoint, server_public_key: meta.peers[0]?.publicKey })}>Use as a site</Button>
            {meta.peers.map((p, i) => <Button key={i} disabled={!target} onClick={() => setPeer({ site_id: target!.id, name: `${meta.interfaceName || "peer"} ${i + 1}`, public_key: p.publicKey, endpoint: p.endpoint, allowed_ips: p.allowedIps, persistent_keepalive: p.keepalive })}>Use peer {i + 1}: {p.publicKey.slice(0, 8)}…</Button>)}
            <Button kind="quiet" onClick={() => setMeta(null)}>Discard</Button></div>
          {!target && !!meta.peers.length && <p className="text-[13px] text-muted">Add a site first, then its peers.</p>}
        </section>)}
      {sites.isPending ? <Loading /> : !sites.data?.length ? <Empty>No sites yet. A site is one remote network that reaches this server through WireGuard, such as Fiber Zone in Wazirabad.</Empty> : sites.data.map((s) => (
        <section key={s.id} className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center justify-between gap-2"><h2>{s.name} <span className="font-mono text-[13px] font-normal text-muted">{[s.interface_name, s.tunnel_address, s.endpoint].filter(Boolean).join("  ")}</span></h2>
            {edit && <div><Button kind="quiet" onClick={() => setPeer({ site_id: s.id, persistent_keepalive: 25 })}>Add peer</Button><Button kind="quiet" onClick={() => setSite(s)}>Edit</Button><Button kind="quiet" onClick={() => setDel({ path: "/wireguard/sites", row: s })}>Delete</Button></div>}</div>
          <Scroll><table className="tbl"><thead><tr><th>Peer</th><th>Status</th><th>AllowedIPs</th><th>Last handshake</th><th>Evidence</th>{edit && <th><span className="sr-only">Actions</span></th>}</tr></thead><tbody>
            {peers.data?.filter((p) => p.site_id === s.id).map((p) => <tr key={p.id}><td className="font-semibold">{p.name}<span className="block font-mono text-[12px] font-normal text-muted">{p.public_key.slice(0, 16)}…</span></td><td><State value={p.status} /></td><td className="font-mono text-[13px]">{p.allowed_ips.join(", ")}</td><td className="whitespace-nowrap">{when(p.last_handshake)}</td><td className="min-w-56 text-[13px]">{p.evidence}</td>{edit && <td className="text-right whitespace-nowrap"><Button kind="quiet" onClick={() => setPeer(p)}>Edit</Button><Button kind="quiet" onClick={() => setDel({ path: "/wireguard/peers", row: p })}>Delete</Button></td>}</tr>)}
            {!peers.data?.some((p) => p.site_id === s.id) && <tr><td colSpan={6} className="text-muted">No peers registered.</td></tr>}</tbody></table></Scroll>
        </section>))}
      <p className="text-[13px] text-muted">Records here never change the tunnel itself. The server's WireGuard interface is managed by the server administrator. Private keys belong under Secrets, where they are encrypted.</p>
      {site && <RecordForm title={site.id ? "Edit site" : "Add site"} initial={site} onClose={() => setSite(null)} submit={saveRecord("/wireguard/sites", gid, site.id)} fields={[{ key: "name", label: "Name", required: true }, { key: "location_id", label: "Location", type: "select", options: locs.data?.map((l) => [l.id, l.name]), nullable: true }, { key: "interface_name", label: "Server interface", mono: true, required: true }, { key: "endpoint", label: "Endpoint", mono: true, hint: "host:port" }, { key: "listen_port", label: "Listen port", type: "number" }, { key: "server_public_key", label: "Server public key", mono: true }, { key: "tunnel_address", label: "Server tunnel address", mono: true }, custom]} />}
      {peer && <RecordForm title={peer.id ? "Edit peer" : "Add peer"} initial={peer} onClose={() => setPeer(null)} submit={(v: Values) => saveRecord("/wireguard/peers", gid, peer.id)(v)} fields={[{ key: "site_id", label: "Site", type: "select", options: sites.data?.map((s) => [s.id, s.name]) }, { key: "name", label: "Name", required: true }, { key: "public_key", label: "Public key", required: true, mono: true, hint: "Never enter a private key." }, { key: "allowed_ips", label: "AllowedIPs", type: "lines", mono: true, required: true }, { key: "tunnel_address", label: "Tunnel address", mono: true }, { key: "endpoint", label: "Endpoint", mono: true, hint: "host:port, if fixed" }, { key: "persistent_keepalive", label: "Persistent keepalive (seconds)", type: "number" }, custom]} />}
      {del && <Confirm title={`Delete ${del.row.name}?`} text="This removes the record from Uplinko Agent. The tunnel on the server is not changed." action="Delete" onClose={() => setDel(null)} onYes={async () => { await api(`${del.path}/${del.row.id}`, { method: "DELETE" }); qc.invalidateQueries(); }} />}
    </Page>
  );
}
