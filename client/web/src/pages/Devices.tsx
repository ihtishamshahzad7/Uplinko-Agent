import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, when, type Row } from "../api";
import { bits, SpanPicker, TimeChart, type Point } from "../Chart";
import { useApp, useCanEdit, useGroupQuery } from "../ctx";
import { custom, CustomList, RecordForm, saveRecord, type F, type Values } from "../RecordForm";
import { Button, Confirm, Empty, ErrorNote, Loading, Modal, Note, Page, Scroll, State } from "../ui";
import { MetricCharts } from "./Checks";

const VENDOR: [string, string][] = [["mikrotik", "MikroTik RouterOS"], ["cisco_ios", "Cisco IOS"], ["cisco_xe", "Cisco IOS XE"], ["cisco_nxos", "Cisco NX-OS"], ["huawei_vrp", "Huawei switch or router (VRP)"], ["huawei_olt", "Huawei OLT (SmartAX)"], ["vsol_olt", "VSOL OLT"], ["other", "Other"]];
const TYPE: [string, string][] = [["router", "Router"], ["switch", "Switch"], ["olt", "OLT"], ["other", "Other"]];
const ACCESS: [string, string][] = [["none", "Not monitored"], ["ping", "Ping only"], ["api-ssl", "RouterOS API over TLS (8729)"], ["api", "RouterOS API, unencrypted (8728)"], ["ssh", "SSH (22)"], ["snmpv3", "SNMPv3, encrypted (161)"], ["snmp", "SNMP v2c, unencrypted (161)"], ["snmpv1", "SNMP v1, unencrypted, for very old devices (161)"], ["telnet", "Telnet, unencrypted, needs an approval (23)"]];
const SNMP = ["snmpv1", "snmp", "snmpv3"], v3 = (v: Values) => v.access_method === "snmpv3";
const PROFILE: [string, string][] = [["", "Detect from the device"], ["mikrotik", "MikroTik"], ["cisco", "Cisco"], ["huawei_vrp", "Huawei switch or router"], ["huawei_olt", "Huawei OLT"]];
const HEALTH: Record<string, [string, string]> = { temperature: ["Temperature", " °C"], serial: ["Serial number", ""], onts_online: ["ONTs online", ""], onts_total: ["ONTs in total", ""], boards: ["Boards", ""], rtt_ms: ["Ping time", " ms"], loss_pct: ["Packet loss", "%"], profile: ["SNMP profile", ""] };
const name = (l: [string, string][], v: string) => l.find((x) => x[0] === v)?.[1] ?? v;

function DeviceForm({ device, preset, onClose, onDone }: { device?: Row; preset?: Values; onClose: () => void; onDone?: (r: unknown) => void }) {
  const gid = useApp().group!.id, locs = useGroupQuery("/locations"), sites = useGroupQuery("/wireguard/sites");
  if (locs.isPending || sites.isPending) return null;
  const opts = (r?: Row[]) => r?.map((x) => [x.id, x.name] as [number, string]);
  const fields: F[] = [
    { key: "name", label: "Name", required: true },
    { key: "vendor", label: "Vendor", type: "select", options: VENDOR }, { key: "device_type", label: "Type", type: "select", options: TYPE },
    { key: "location_id", label: "Location", type: "select", options: opts(locs.data), nullable: true },
    { key: "site_id", label: "Reached through WireGuard site", type: "select", options: opts(sites.data), nullable: true, hint: "If this tunnel is down, the device is shown as unknown instead of down." },
    { key: "mgmt_address", label: "Management IP address", nullable: true, mono: true },
    { key: "access_method", label: "How to read it", type: "select", options: ACCESS },
    { key: "port", label: "Port", type: "number", hint: "Leave empty for the default.", show: (v) => !["none", "ping"].includes(v.access_method) },
    { key: "auth", label: "SNMPv3 authentication", type: "select", options: [["sha256", "SHA-256"], ["sha512", "SHA-512"], ["sha1", "SHA-1 (older devices, RouterOS)"], ["md5", "MD5 (weak, last resort)"]], show: v3 },
    { key: "priv", label: "SNMPv3 encryption", type: "select", options: [["aes128", "AES-128"], ["aes256", "AES-256"], ["aes256c", "AES-256 (Cisco variant)"], ["des", "DES (weak, last resort)"]], show: v3 },
    { key: "context", label: "SNMPv3 context", hint: "Empty for almost every device.", show: v3 },
    { key: "profile", label: "Vendor values over SNMP", type: "select", options: PROFILE, show: (v) => SNMP.includes(v.access_method) },
    { key: "polling_enabled", label: "Monitor continuously", type: "check", show: (v) => v.access_method !== "none" },
    ...([["poll_interval_seconds", "Read every (seconds)"], ["timeout_seconds", "Timeout (seconds)"], ["retries", "Retries"]] as const).map(([key, label]) => ({ key, label, type: "number" as const, hint: "Empty = as set for the network.", show: (v: Values) => v.access_method !== "none" })), custom,
  ];
  const send = ({ auth, priv, context, profile, ...v }: Values) => saveRecord("/devices", gid, device?.id)({ ...v, snmp_options: { profile, ...(v3(v) ? { auth, priv, context } : {}) } });
  return <RecordForm title={device ? "Edit device" : "Add device"} fields={fields} initial={{ auth: "sha256", priv: "aes128", ...(device ? { ...device, ...device.snmp_options } : { vendor: "mikrotik", device_type: "router", access_method: "none", ...preset }) }} submit={send} onClose={onClose} onDone={onDone} />;
}

const VIEW = { all: ["Devices", ""], mikrotik: ["MikroTik devices", "Read with a read-only account over the RouterOS API, SSH or SNMP. Works with RouterOS 6 and 7."], cisco: ["Cisco devices", "Read with show commands over SSH, or over SNMP. Devices that only support old SSH algorithms can be read with SNMPv3."] } as const;

export function Devices({ view = "all" }: { view?: keyof typeof VIEW }) {
  const q = useGroupQuery("/devices", { refetch: 30_000 }), found = useGroupQuery<{ name: string; address: string; platform: string; seen_by: string[] }[]>("/devices/discovered");
  const [s, setS] = useState(""), [form, setForm] = useState<Values | null>(null), nav = useNavigate(), edit = useCanEdit();
  const mine = q.data?.filter((d) => view === "all" || d.vendor.startsWith(view));
  const rows = mine?.filter((d) => `${d.name} ${d.mgmt_address ?? ""} ${d.model}`.toLowerCase().includes(s.toLowerCase()));
  return (
    <Page title={VIEW[view][0]} intro={VIEW[view][1]} actions={edit && <Button kind="main" onClick={() => setForm(view === "cisco" ? { vendor: "cisco_ios", device_type: "switch" } : {})}>Add device</Button>}>
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !mine?.length ? <Empty>{view === "all" ? "No devices yet. Devices named in voice or Excel records appear here automatically as unverified." : "No device of this vendor yet. Add one, or set the vendor on a device that came from voice or Excel."}</Empty> : (
        <>
          <input className="input max-w-xs" type="search" aria-label="Search devices" placeholder="Search by name, address or model" value={s} onChange={(e) => setS(e.target.value)} />
          <Scroll><table className="tbl"><thead><tr><th>Device</th><th>Status</th><th>Address</th><th>Model</th><th>Record</th></tr></thead><tbody>
            {rows?.map((d) => <tr key={d.id}><td><Link className="font-semibold hover:underline" to={`/devices/${d.id}`}>{d.name}</Link><span className="block text-[13px] text-muted">{name(TYPE, d.device_type)}</span></td>
              <td><State value={d.status} /><span className="block text-[13px] text-muted">{d.access_method === "none" ? "Not monitored" : when(d.status_checked_at)}</span></td>
              <td className="font-mono text-[13px]">{d.mgmt_address ?? ""}</td><td>{d.model}<span className="block text-[13px] text-muted">{d.os_version}</span></td><td><State value={d.verification_state} /></td></tr>)}
            {!rows?.length && <tr><td colSpan={5} className="text-muted">No device matches this search.</td></tr>}
          </tbody></table></Scroll>
        </>
      )}
      {view === "all" && !!found.data?.length && (
        <section className="flex flex-col gap-2"><h2>Seen by your devices, not in the inventory</h2>
          <Scroll><table className="tbl"><tbody>{found.data.map((n) => <tr key={n.name}><td className="font-semibold">{n.name}</td><td className="font-mono text-[13px]">{n.address}</td><td>{n.platform}</td><td className="text-muted">Seen by {n.seen_by.join(", ")}</td>
            <td>{edit && <Button onClick={() => setForm({ name: n.name, mgmt_address: n.address, vendor: "other", device_type: "other" })}>Add</Button>}</td></tr>)}</tbody></table></Scroll></section>
      )}
      {form && <DeviceForm preset={form} onClose={() => setForm(null)} onDone={(r) => nav(`/devices/${(r as Row).id}`)} />}
    </Page>
  );
}

function Traffic({ device, port, onClose }: { device: number; port: Values; onClose: () => void }) {
  const [span, setSpan] = useState("24h"), q = useQuery({ queryKey: ["traffic", device, port.id, span], queryFn: () => api<{ step: number; points: Point[] }>(`/devices/${device}/interfaces/${port.id}/history?span=${span}`) });
  const sum = (k: string) => q.data!.points.reduce((s, p) => s + ((p[k] as number) ?? 0), 0);
  return (
    <Modal title={`Traffic of ${port.name}`} wide onClose={onClose}><div className="flex flex-col gap-4"><SpanPicker value={span} onChange={setSpan} /><ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : q.data && <><TimeChart title="Average traffic" step={q.data.step} points={q.data.points} format={bits} series={[{ key: "rx", name: "In", color: "var(--series-1)" }, { key: "tx", name: "Out", color: "var(--series-2)" }]} />
        {q.data.points.length > 0 && <p className="text-muted">{sum("errors").toLocaleString("en-GB")} errors and {sum("discards").toLocaleString("en-GB")} discarded packets in this period.</p>}</>}</div></Modal>
  );
}

export function DeviceDetail() {
  const id = Number(useParams().id), qc = useQueryClient(), nav = useNavigate(), edit = useCanEdit(), admin = useApp().user.role === "admin";
  const q = useQuery({ queryKey: ["device", id], queryFn: () => api<Row>(`/devices/${id}`), refetchInterval: 30_000 });
  const [mode, setMode] = useState(""), [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null), [busy, setBusy] = useState(false), [port, setPort] = useState<Values>({});
  if (q.isPending) return <Loading />;
  if (!q.data) return <Page title="Device"><ErrorNote error={q.error} /></Page>;
  const d = q.data, needsCred = !["none", "ping"].includes(d.access_method);
  const readNow = async () => {
    setBusy(true); setMsg(null);
    try { const r = await api<Values>(`/devices/${id}/collect`, { method: "POST" }); setMsg({ ok: true, text: `Read ${r.interfaces} interfaces, ${r.vlans} VLANs, ${r.routes} routes and ${r.neighbors} neighbours.` }); }
    catch (e) { setMsg({ ok: false, text: (e as Error).message }); }
    setBusy(false); qc.invalidateQueries();
  };
  return (
    <Page title={d.name} intro={[d.status_evidence, d.source_ref && `Source: ${d.source_ref}`].filter(Boolean).join(". ")} actions={edit && <><Button kind="danger" onClick={() => setMode("delete")}>Delete</Button><Button onClick={() => setMode("edit")}>Edit</Button>{needsCred && <Button onClick={() => setMode("cred")}>{d.has_credential ? "Replace credential" : "Set credential"}</Button>}<Button kind="main" disabled={busy || d.access_method === "none"} onClick={readNow}>{busy ? "Reading…" : "Read device now"}</Button></>}>
      {msg && <Note tone={msg.ok ? "ok" : "error"}>{msg.text}</Note>}
      {needsCred && !d.has_credential && <Note tone="warn">No credential is saved. Create a read-only account on the device, then set it here. The setup guide lists the commands.</Note>}
      {!!d.collect_warnings.length && <Note tone="warn">{d.collect_warnings.join(". ")}</Note>}
      <dl className="panel grid gap-x-8 gap-y-3 p-4 sm:grid-cols-2 lg:grid-cols-4">
        {([["Status", <State value={d.status} />], ["Record", <State value={d.verification_state} />], ["Vendor", name(VENDOR, d.vendor)], ["Access", name(ACCESS, d.access_method)], ["Management address", d.mgmt_address ?? "not set"], ["Reported name", d.identity || "not read"],
          ["Model", d.model || "not read"], ["Version", d.os_version || "not read"], ["Uptime", d.uptime || "not read"], ["CPU, memory", d.cpu_load == null ? "not read" : `${d.cpu_load}%, ${d.memory_used_pct ?? "?"}%`], ...Object.entries(d.health as Values).filter(([k]) => HEALTH[k]).map(([k, v]) => [HEALTH[k][0], `${v}${HEALTH[k][1]}`] as const), ["Last read", when(d.collected_at)], ["Last checked", when(d.status_checked_at)]] as const)
          .map(([k, v]) => <div key={k}><dt className="text-[13px] text-muted">{k}</dt><dd className="break-words">{v}</dd></div>)}
      </dl>
      {!!Object.keys(d.custom).length && <div className="panel p-4"><CustomList value={d.custom} /></div>}
      {d.host_fingerprint && <p className="text-[13px] text-muted">Pinned identity key <span className="font-mono break-all">{d.host_fingerprint}</span> {admin && <button className="underline" onClick={async () => { await api(`/devices/${id}/reset-fingerprint`, { method: "POST" }); qc.invalidateQueries(); }}>Forget it</button>}</p>}
      {d.access_method === "telnet" && <Note tone="warn">Telnet sends the password unencrypted. {d.telnet_approved_for ? `Approved by ${d.telnet_approved_by} for ${d.telnet_approved_for}.` : "An administrator must approve it for this device, and its address must be inside an isolated management network."} {admin && <button className="underline" onClick={async () => { setMsg(null); try { await api(`/devices/${id}/telnet-approval`, { body: { approved: !d.telnet_approved_for } }); } catch (e) { setMsg({ ok: false, text: (e as Error).message }); } qc.invalidateQueries(); }}>{d.telnet_approved_for ? "Withdraw the approval" : "Approve for this device"}</button>}</Note>}
      <section className="flex flex-col gap-2"><div className="flex items-center justify-between gap-3"><h2>Interfaces</h2>{edit && <Button onClick={() => { setPort({}); setMode("port"); }}>Add interface by hand</Button>}</div>{d.interfaces.length ? <Scroll><table className="tbl"><thead><tr><th>Interface</th><th>State</th><th>Description</th><th>VLANs</th><th>Traffic in, out</th><th>Errors</th><th>Discards</th></tr></thead><tbody>
        {d.interfaces.map((i: Row) => <tr key={i.id}><td className="font-mono text-[13px]">{i.name}{i.source !== "device" && edit && <button className="block font-sans underline" onClick={() => { setPort({ ...i, addresses: d.addresses.filter((a: Row) => a.interface_name === i.name).map((a: Row) => a.address) }); setMode("port"); }}>Entered by hand, edit</button>}</td><td>{i.admin_up === false ? <span className="text-muted">Disabled</span> : i.oper_up == null ? <State value="UNKNOWN" /> : <span className={i.oper_up ? "text-live font-medium" : "text-down font-medium"}>{i.oper_up ? "Up" : "Down"}</span>}</td><td>{i.description}</td><td className="font-mono text-[13px]">{i.vlans.slice(0, 12).join(", ")}{i.vlans.length > 12 && ` and ${i.vlans.length - 12} more`}</td><td className="text-[13px] whitespace-nowrap">{i.source === "device" && (i.rx_bps != null || i.sampled_at) && <button className="text-left font-mono underline decoration-line underline-offset-2" aria-label={`Traffic history of ${i.name}`} onClick={() => { setPort(i); setMode("traffic"); }}>{i.rx_bps == null ? "History" : <>{bits(i.rx_bps)}<br />{bits(i.tx_bps)}</>}</button>}{!!i.speed_bps && <span className="block text-muted">of {bits(i.speed_bps)}</span>}</td><td className="font-mono text-[13px]">{i.counters.rx_errors == null ? "" : i.counters.rx_errors + (i.counters.tx_errors ?? 0)}{i.errors_added > 0 && <span className="text-degraded"> +{i.errors_added}</span>}</td><td className="font-mono text-[13px]">{i.counters.rx_drops == null ? "" : i.counters.rx_drops + (i.counters.tx_drops ?? 0)}{i.discards_added > 0 && <span className="text-degraded"> +{i.discards_added}</span>}</td></tr>)}</tbody></table></Scroll> : <p className="text-muted">Nothing has been read from this device yet.</p>}</section>
      {([["VLANs", d.vlans, (v: Row) => `${v.vid} ${v.name}`], ["Addresses", d.addresses, (a: Row) => `${a.address} on ${a.interface_name}`], ["Routes (static, connected, default)", d.routes, (r: Row) => `${r.prefix} via ${r.next_hop || "direct"}, ${r.protocol}`], ["Bridges", d.bridges, (b: Row) => `${b.name} ${b.protocol}${b.vlan_filtering === "true" ? ", VLAN filtering" : ""}`], ["Client routes", Object.entries(d.route_checks).map(([p, r]) => ({ p, ...(r as object) })) as unknown as Row[], (r: Row) => `${r.p} ${r.present ? `via ${r.via}` : "not found as an exact route"}`], ["ARP", d.arp, (a: Row) => `${a.address} ${a.mac} ${a.interface}`], ["Neighbours", d.neighbors, (n: Row) => `${n.local_interface}: ${n.name} ${n.remote_interface}${n.protocol ? ` (${n.protocol.toUpperCase()})` : ""}`]] as [string, Row[], (r: Row) => string][])
        .filter(([, l]) => l.length).map(([t, l, f]) => <details key={t} className="panel px-4 py-3"><summary className="font-semibold">{t} <span className="font-normal text-muted">{l.length}</span></summary><ul className="mt-2 columns-1 font-mono text-[13px] md:columns-2">{l.slice(0, 500).map((x, i) => <li key={i} className="break-words">{f(x)}</li>)}</ul></details>)}
      {!!d.collected_at && <MetricCharts url={`/devices/${id}/history`} only={["cpu_load", "memory_used_pct", "temperature", "rtt_ms", "onts_online"]} />}
      {mode === "traffic" && <Traffic device={id} port={port} onClose={() => setMode("")} />}
      {mode === "edit" && <DeviceForm device={d} onClose={() => setMode("")} />}
      {mode === "port" && <RecordForm title={port.id ? "Edit interface" : "Add interface"} initial={port} onClose={() => setMode("")} submit={(v) => api(`/devices/${id}/interfaces`, { method: "PUT", body: { ...v, vlans: v.vlans.map(Number) } })}
        fields={[{ key: "name", label: "Name", required: true, mono: true, hint: "As the device calls it, such as ether1 or Gi1/0/10. A later reading of the device confirms it." }, { key: "description", label: "Description" }, { key: "addresses", label: "IP addresses", type: "lines", mono: true, hint: "One per line, such as 10.10.0.1/24" }, { key: "vlans", label: "VLANs", type: "tags", mono: true, hint: "Separated by commas" }]} />}
      {mode === "cred" && <RecordForm title="Read-only credential" initial={{}} onClose={() => setMode("")} submit={(v) => api(`/devices/${id}/credential`, { method: "PUT", body: ["snmp", "snmpv1"].includes(d.access_method) ? { secret: v.secret } : v })}
        fields={[...(["snmp", "snmpv1"].includes(d.access_method) ? [] : [{ key: "username", label: "Username", required: true }]), { key: "secret", label: ["snmp", "snmpv1"].includes(d.access_method) ? "Community" : "Password", type: "password" as const, required: true, hint: d.access_method === "snmpv3" ? "Authentication password, at least 8 characters." : "Encrypted on the server and never shown again. Do not use an administrator account." }, ...(d.access_method === "snmpv3" ? [{ key: "privacy_secret", label: "Encryption password", type: "password" as const, hint: "At least 8 characters. Leave empty only if the device has no encryption." }] : [])]} />}
      {mode === "delete" && <Confirm title={`Delete ${d.name}?`} text="This removes the device, its credential and everything read from it. A device that is part of a transmission cannot be deleted." action="Delete device" onClose={() => setMode("")} onYes={async () => { await api(`/devices/${id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["g"] }); nav("/devices"); }} />}
    </Page>
  );
}
