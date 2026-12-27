import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, when, type Row } from "../api";
import { SpanPicker, TimeChart, type Point } from "../Chart";
import { useApp, useCanEdit, useGroupQuery } from "../ctx";
import { custom, CustomList, RecordForm, saveRecord, type F, type Values } from "../RecordForm";
import { Button, Confirm, Empty, ErrorNote, Loading, Modal, Note, Page, Scroll, State } from "../ui";

export const KIND: [string, string][] = [["icmp", "Ping (ICMP)"], ["tcp", "TCP port"], ["http", "Website (HTTP)"], ["https", "Website (HTTPS)"], ["tls", "TLS certificate"], ["dns", "DNS server"], ["ntp", "NTP server"]];
const kindName = (k: string) => KIND.find((x) => x[0] === k)?.[1] ?? k;
const target = (c: Values) => `${c.host}${c.port ? `:${c.port}` : ""}`;
const is = (...k: string[]) => (v: Values) => k.includes(v.kind);
const ms = (v: number | null | undefined) => (v == null ? "not known" : `${Number(v.toFixed(v < 10 ? 2 : 0)).toLocaleString("en-GB")} ms`);

function CheckForm({ check, preset, onClose, onDone }: { check?: Row; preset?: Values; onClose: () => void; onDone?: (r: unknown) => void }) {
  const gid = useApp().group!.id, devices = useGroupQuery("/devices"), clients = useGroupQuery("/clients");
  if (devices.isPending || clients.isPending) return null;
  const opts = (r?: Row[]) => r?.map((x) => [x.id, x.name] as [number, string]);
  const fields: F[] = [
    { key: "name", label: "Name", required: true }, { key: "kind", label: "What to check", type: "select", options: KIND },
    { key: "host", label: "Address or host name", required: true, mono: true, hint: "Without https:// or a path. The address must be inside the approved networks." },
    { key: "port", label: "Port", type: "number", hint: "Leave empty for the usual port.", show: (v) => v.kind !== "icmp" },
    { key: "path", label: "Page", mono: true, hint: "Such as /login. Redirects are reported, not followed.", show: is("http", "https") },
    { key: "expect_status", label: "Accepted status codes", mono: true, hint: "Empty accepts 200-399.", show: is("http", "https") }, { key: "contains", label: "Text that must be on the page", show: is("http", "https") },
    { key: "server_name", label: "Name in the certificate, if different", mono: true, show: is("https", "tls") },
    { key: "ca", label: "Own certificate authority", type: "area", mono: true, hint: "Only for a private authority: paste its certificate (PEM), never a key.", show: is("https", "tls") },
    { key: "query", label: "Name to resolve", mono: true, show: is("dns") }, { key: "record", label: "Record type", type: "select", options: ["A", "AAAA", "CNAME", "MX", "NS", "TXT", "SOA", "PTR"].map((x) => [x, x]), show: is("dns") }, { key: "expect", label: "Expected answer", mono: true, hint: "Empty accepts any answer.", show: is("dns") },
    { key: "max_offset_ms", label: "Largest clock difference (ms)", type: "number", show: is("ntp") },
    { key: "warn_ms", label: "Warn if slower than (ms)", type: "number", hint: "Empty = no warning." },
    { key: "interval_seconds", label: "Check every (seconds)", type: "number", hint: "30 to 86400" }, { key: "timeout_seconds", label: "Timeout (seconds)", type: "number" }, { key: "down_after_failures", label: "Failures before it counts as down", type: "number" },
    { key: "device_id", label: "Device", type: "select", options: opts(devices.data), nullable: true }, { key: "client_id", label: "Customer or branch", type: "select", options: opts(clients.data), nullable: true },
    { key: "enabled", label: "Check continuously", type: "check" }, custom];
  const optional = ["path", "expect_status", "contains", "server_name", "ca", "query", "record", "expect", "max_offset_ms", "warn_ms"];
  const initial = { kind: "https", record: "A", max_offset_ms: 1000, interval_seconds: 300, timeout_seconds: 10, down_after_failures: 3, enabled: true, ...preset, ...check, ...check?.options };
  const send = (v: Values) => {
    const options = Object.fromEntries(optional.filter((k) => v[k] !== "" && v[k] !== null && v[k] !== undefined).map((k) => [k, v[k]]));
    return saveRecord("/checks", gid, check?.id)({ ...Object.fromEntries(Object.entries(v).filter(([k]) => !optional.includes(k))), options });
  };
  return <RecordForm title={check ? "Edit check" : "Add service check"} fields={fields} initial={initial} submit={send} onClose={onClose} onDone={onDone} />;
}

export function Checks() {
  const q = useGroupQuery("/checks", { refetch: 20_000 }), edit = useCanEdit(), nav = useNavigate(), [form, setForm] = useState(false), [kind, setKind] = useState(""), [s, setS] = useState("");
  const rows = q.data?.filter((c) => (!kind || c.kind === kind) && `${c.name} ${c.host}`.toLowerCase().includes(s.toLowerCase()));
  return (
    <Page title="Service checks" intro="Websites, DNS, NTP, ports and ping, tested from this server. Only addresses inside the approved networks are contacted." actions={edit && <Button kind="main" onClick={() => setForm(true)}>Add service check</Button>}>
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No service checks yet. Add one for a website, a DNS or NTP server, a TCP port, or an address that should answer ping.</Empty> : <>
        <div className="flex flex-wrap gap-3"><input className="input max-w-xs" type="search" aria-label="Search checks" placeholder="Search by name or address" value={s} onChange={(e) => setS(e.target.value)} />
          <select className="input max-w-48" aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All kinds</option>{KIND.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></div>
        <Scroll><table className="tbl"><thead><tr><th>Check</th><th>State</th><th>Response</th><th>Result</th><th>Last success</th></tr></thead><tbody>
          {rows?.map((c) => <tr key={c.id}><td><Link className="font-semibold hover:underline" to={`/checks/${c.id}`}>{c.name}</Link><span className="block text-[13px] text-muted">{kindName(c.kind)} <span className="font-mono">{target(c)}</span></span></td>
            <td>{c.enabled ? <State value={c.state} /> : <span className="text-muted">Switched off</span>}</td><td className="font-mono text-[13px] whitespace-nowrap">{c.response_ms == null ? "" : ms(c.response_ms)}</td><td className="min-w-64 text-[13px]">{c.evidence}</td><td className="whitespace-nowrap">{when(c.last_success_at)}</td></tr>)}
          {!rows?.length && <tr><td colSpan={5} className="text-muted">No check matches these filters.</td></tr>}</tbody></table></Scroll></>}
      {form && <CheckForm onClose={() => setForm(false)} onDone={(r) => nav(`/checks/${(r as Row).id}`)} />}
    </Page>
  );
}

type History = { step: number; metrics: Record<string, { t: number; avg: number; min: number; max: number }[]> };
const METRIC: Record<string, [string, (v: number | null | undefined) => string]> = {
  response_ms: ["Response time", ms], loss_pct: ["Packet loss", (v) => (v == null ? "not known" : `${v}%`)], offset_ms: ["Clock difference", ms], cert_days: ["Days until the certificate expires", (v) => (v == null ? "not known" : `${Math.round(v)}`)],
  cpu_load: ["Processor", (v) => (v == null ? "not known" : `${v}%`)], memory_used_pct: ["Memory", (v) => (v == null ? "not known" : `${v}%`)], temperature: ["Temperature", (v) => (v == null ? "not known" : `${v} °C`)], rtt_ms: ["Ping time", ms],
  onts_online: ["ONTs online", (v) => (v == null ? "not known" : `${Math.round(v)}`)] };

export function MetricCharts({ url, only }: { url: string; only?: string[] }) {
  const [span, setSpan] = useState("24h"), q = useQuery({ queryKey: ["history", url, span], queryFn: () => api<History>(`${url}?span=${span}`), refetchInterval: 60_000 });
  const keys = Object.keys(METRIC).filter((k) => q.data?.metrics[k] && (!only || only.includes(k)));
  return (
    <section className="flex flex-col gap-3"><div className="flex flex-wrap items-center justify-between gap-3"><h2>History</h2><SpanPicker value={span} onChange={setSpan} /></div><ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !keys.length ? <p className="text-muted">Nothing has been measured in this period.</p> : <div className="grid gap-4 xl:grid-cols-2">{keys.map((k) => <div key={k} className="panel p-4">
        <TimeChart title={METRIC[k][0]} step={q.data!.step} format={METRIC[k][1]} series={[{ key: "avg", name: METRIC[k][0], color: "var(--series-1)" }]} points={q.data!.metrics[k] as Point[]} /></div>)}</div>}
    </section>
  );
}

export function CheckDetail() {
  const id = Number(useParams().id), qc = useQueryClient(), nav = useNavigate(), edit = useCanEdit(), [mode, setMode] = useState("");
  const q = useQuery({ queryKey: ["check", id], queryFn: () => api<Row>(`/checks/${id}`), refetchInterval: 20_000 });
  const run = useMutation({ mutationFn: () => api(`/checks/${id}/run`, { method: "POST" }), onSettled: () => qc.invalidateQueries() });
  if (q.isPending) return <Loading />;
  if (!q.data) return <Page title="Service check"><ErrorNote error={q.error} /></Page>;
  const c = q.data, a = c.details.assessment, j = c.job;
  const facts: [string, React.ReactNode][] = [["State", c.enabled ? <State value={c.state} /> : "Switched off"], ["Kind", kindName(c.kind)], ["Target", <span className="font-mono">{target(c)}</span>], ["Contacted address", c.details.address ?? "not yet"], ["Response", c.response_ms == null ? "none" : ms(c.response_ms)],
    ["Checked every", `${c.interval_seconds} seconds`], ["Last checked", when(c.last_checked_at)], ["Last success", when(c.last_success_at)], ...(j?.consecutive_failures ? [["Failures in a row", j.consecutive_failures] as [string, React.ReactNode]] : []),
    ...(c.details.tls_version ? [["Encryption in use", `${c.details.tls_version}, ${c.details.cipher}`] as [string, React.ReactNode]] : []), ...(c.details.stratum ? [["Stratum", c.details.stratum] as [string, React.ReactNode]] : []), ...(c.details.answers ? [["Answers", c.details.answers.join(", ")] as [string, React.ReactNode]] : []),
    ...(c.details.location ? [["Redirects to", c.details.location] as [string, React.ReactNode]] : [])];
  return (
    <Page title={c.name} intro={c.evidence} actions={edit && <><Button kind="danger" onClick={() => setMode("delete")}>Delete</Button><Button onClick={() => setMode("edit")}>Edit</Button><Button kind="main" disabled={run.isPending} onClick={() => run.mutate()}>{run.isPending ? "Checking…" : "Check now"}</Button></>}>
      <ErrorNote error={run.error} />
      <dl className="panel grid gap-x-8 gap-y-3 p-4 sm:grid-cols-2 lg:grid-cols-4">{facts.map(([k, v]) => <div key={k}><dt className="text-[13px] text-muted">{k}</dt><dd className="break-words">{v}</dd></div>)}</dl>
      {a?.protocols && <p>Protocols accepted: {Object.entries(a.protocols).filter(([, v]) => v).map(([k]) => k).join(", ") || "none"}. {a.weak_ciphers?.length ? <span className="text-down">Weak ciphers: {a.weak_ciphers.join(", ")}.</span> : "No weak ciphers found."} <Link className="underline" to="/certificates">Certificates</Link></p>}
      <CustomList value={c.custom} />
      <MetricCharts url={`/checks/${id}/history`} />
      {mode === "edit" && <CheckForm check={c} onClose={() => setMode("")} />}
      {mode === "delete" && <Confirm title={`Delete ${c.name}?`} text="Its results and alerts are removed. Certificates that were seen stay in the certificate list." action="Delete check" onClose={() => setMode("")} onYes={async () => { await api(`/checks/${id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["g"] }); nav("/checks"); }} />}
    </Page>
  );
}

const GRADE: Record<string, [string, string]> = { good: ["Good", "text-live"], acceptable: ["Acceptable, no TLS 1.3", ""], weak: ["Outdated", "text-down"] };

export function Certificates() {
  const gid = useApp().group!.id, edit = useCanEdit(), [old, setOld] = useState(false), [open, setOpen] = useState<Row | null>(null), [preset, setPreset] = useState<Values | null>(null), q = useGroupQuery(`/certificates?include_old=${old}`, { refetch: 60_000 });
  const find = useMutation({ mutationFn: () => api<{ found: Values[]; addresses: number; not_approved: number; ports: number[] }>(`/certificates/discover?group_id=${gid}`, { method: "POST" }) });
  const left = (d: number) => (d < 0 ? <span className="font-medium text-down">Expired</span> : <span className={d <= 14 ? "font-medium text-down" : d <= 30 ? "font-medium text-stale" : ""}>{d} days</span>);
  return (
    <Page title="Certificates" intro="Every certificate that HTTPS and TLS checks have seen. A reminder is created before each one expires, and closed when a new certificate appears." actions={edit && <><Button disabled={find.isPending} onClick={() => find.mutate()}>{find.isPending ? "Searching…" : "Find certificates"}</Button><Button kind="main" onClick={() => setPreset({ kind: "tls", interval_seconds: 21600 })}>Watch a certificate</Button></>}>
      <ErrorNote error={q.error ?? find.error} />
      {find.data && <section className="flex flex-col gap-2"><h2>Found on recorded addresses</h2><p className="text-muted">{find.data.addresses} addresses of devices and services were tested on ports {find.data.ports.join(", ")}.{find.data.not_approved > 0 && ` ${find.data.not_approved} of them are not inside the approved networks and were not contacted.`}</p>
        {find.data.found.length ? <Scroll><table className="tbl"><tbody>{find.data.found.map((f) => <tr key={f.host + f.port}><td className="font-semibold">{f.name}<span className="block font-mono text-[13px] font-normal text-muted">{f.host}:{f.port}</span></td><td>{f.service}</td><td>{f.subject}</td><td className="whitespace-nowrap">until {when(f.not_after)}</td>
          <td className="text-right">{f.monitored ? <span className="text-muted">Watched</span> : edit && <Button onClick={() => setPreset({ kind: "tls", name: `${f.name} ${f.service}`.slice(0, 120), host: f.host, port: f.port, device_id: f.device_id, interval_seconds: 21600 })}>Watch</Button>}</td></tr>)}</tbody></table></Scroll> : <p className="text-muted">No TLS service answered.</p>}</section>}
      <label className="flex items-center gap-2"><input type="checkbox" checked={old} onChange={(e) => setOld(e.target.checked)} />Show replaced certificates</label>
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No certificates yet. Search the addresses you have recorded, or add the name of a website.</Empty> : <Scroll><table className="tbl"><thead><tr><th>Address</th><th>Time left</th><th>Issued by</th><th>Chain</th><th>Host name</th><th>Encryption</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>
        {q.data.map((c) => <tr key={c.id}><td><span className="font-semibold">{c.host}</span><span className="font-mono text-[13px] text-muted">:{c.port}</span>{!c.is_current && <span className="block text-[13px] text-muted">Replaced, last seen {when(c.last_seen_at)}</span>}</td><td>{left(c.days_left)}<span className="block text-[13px] text-muted">{new Date(c.not_after).toLocaleDateString("en-GB", { dateStyle: "medium" })}</span></td><td>{c.issuer}</td>
          <td>{c.chain_ok ? <span className="text-live">Trusted</span> : <span className="text-down">Not trusted</span>}</td><td>{c.hostname_ok ? <span className="text-live">Matches</span> : <span className="text-down">Different</span>}</td><td className={GRADE[c.grade]?.[1]}>{GRADE[c.grade]?.[0] ?? "Not tested"}</td><td className="text-right"><Button kind="quiet" onClick={() => setOpen(c)}>Details</Button></td></tr>)}</tbody></table></Scroll>}
      {open && <Modal title={open.subject || open.host} onClose={() => setOpen(null)}><div className="flex flex-col gap-4">{open.chain_error && <Note tone="error">{open.chain_error}</Note>}
        <dl className="grid gap-3 sm:grid-cols-2">{([["Valid from", new Date(open.not_before).toLocaleString("en-GB")], ["Valid until", new Date(open.not_after).toLocaleString("en-GB")], ["Key", open.key], ["Signature", open.signature], ["Names", open.sans.join(", ") || "none"], ["Serial", open.serial], ["Protocols", Object.entries(open.protocols).filter(([, v]) => v).map(([k]) => k).join(", ") || "not tested"], ["Weak ciphers", open.weak_ciphers.join(", ") || "none found"], ["First seen", when(open.first_seen_at)], ["SHA-256", open.fingerprint]] as const).map(([k, v]) => <div key={k}><dt className="text-[13px] text-muted">{k}</dt><dd className="break-all">{v}</dd></div>)}</dl>
        <div><h2>Chain sent by the server</h2><ol className="mt-1 list-decimal pl-5">{open.chain.map((x: Values, i: number) => <li key={i}>{x.subject}<span className="block text-[13px] text-muted">issued by {x.issuer}</span></li>)}</ol></div></div></Modal>}
      {preset && <CheckForm preset={preset} onClose={() => setPreset(null)} />}
    </Page>
  );
}

const SEVERITY = ["Emergency", "Alert", "Critical", "Error", "Warning", "Notice", "Information", "Debug"];

export function Logs() {
  const admin = useApp().user.role === "admin", devices = useGroupQuery("/devices"), [dev, setDev] = useState(""), [sev, setSev] = useState("7"), [q, setQ] = useState(""), [text, setText] = useState("");
  const st = useQuery({ queryKey: ["syslog-status"], queryFn: () => api<Values>("/syslog/status"), refetchInterval: 30_000 });
  const rows = useGroupQuery(`/syslog?max_severity=${sev}${dev ? `&device_id=${dev}` : ""}${text ? `&q=${encodeURIComponent(text)}` : ""}`, { refetch: 10_000 }), filtered = dev || sev !== "7" || text;
  return (
    <Page title="Device logs" intro="Syslog messages from known devices. Messages from any other sender are counted and thrown away.">
      <ErrorNote error={rows.error} />
      {st.data && !st.data.enabled && <Note tone="warn">{admin ? <>Log collection is off. Turn it on with <code className="font-mono">sudo bash install.sh --syslog-port 514</code>, then point the devices' remote logging at this server.</> : "Log collection is off. The administrator can turn it on."}</Note>}
      {st.data?.enabled && !st.data.running && <Note tone="error">The log receiver is not running.</Note>}
      <form className="flex flex-wrap gap-3" onSubmit={(e) => { e.preventDefault(); setText(q.trim()); }}><input className="input max-w-xs" type="search" aria-label="Search text" placeholder="Search in messages" value={q} onChange={(e) => { setQ(e.target.value); if (!e.target.value) setText(""); }} />
        <select className="input max-w-52" aria-label="Device" value={dev} onChange={(e) => setDev(e.target.value)}><option value="">All devices</option>{devices.data?.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
        <select className="input max-w-52" aria-label="Severity" value={sev} onChange={(e) => setSev(e.target.value)}><option value="7">All severities</option><option value="4">Warnings and worse</option><option value="3">Errors and worse</option><option value="2">Critical and worse</option></select><Button type="submit">Search</Button></form>
      {rows.isPending ? <Loading /> : !rows.data?.length ? <Empty>{filtered ? "No message matches these filters." : "No messages yet."}</Empty> : <Scroll><table className="tbl"><thead><tr><th>Received</th><th>Device</th><th>Severity</th><th>Message</th></tr></thead><tbody>
        {rows.data.map((m) => <tr key={m.id}><td className="whitespace-nowrap">{new Date(m.at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" })}</td><td className="font-semibold whitespace-nowrap">{m.device}</td><td className={m.severity <= 3 ? "font-medium text-down" : m.severity === 4 ? "font-medium text-stale" : ""}>{SEVERITY[m.severity]}</td><td className="min-w-80 font-mono text-[13px] break-words">{m.program && <span className="text-muted">{m.program}: </span>}{m.message}</td></tr>)}</tbody></table></Scroll>}
      {!!st.data?.unknown?.length && <details className="panel px-4 py-3"><summary className="font-semibold">Senders that no device matches <span className="font-normal text-muted">{st.data.unknown.length}</span></summary><p className="mt-2 text-muted">Add the device with this management address, inside an approved network, to keep its messages.</p><ul className="mt-2 font-mono text-[13px]">{st.data.unknown.map((u: Values) => <li key={u.address}>{u.address} ({u.messages})</li>)}</ul></details>}
      {!!st.data?.ambiguous?.length && <Note tone="warn">These addresses belong to more than one device, so their messages cannot be assigned: {st.data.ambiguous.join(", ")}</Note>}
    </Page>
  );
}

export function Schedule() {
  const q = useGroupQuery<{ summary: Values; jobs: Row[] }>("/schedule", { refetch: 5_000 }), s = q.data?.summary;
  return (
    <Page title="Collection schedule" intro="When each device and check is read next. A target is never read twice at the same time.">
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.jobs.length ? <Empty>Nothing is scheduled. Turn on continuous monitoring for a device, or add a service check.</Empty> : <>
        <dl className="panel grid grid-cols-2 gap-4 p-4 sm:grid-cols-4">{[["Scheduled", s!.scheduled], ["Running now", s!.running], ["Failing", s!.failing], ["Behind schedule", s!.behind_seconds > 5 ? `${s!.behind_seconds} s` : "no"]].map(([k, v]) => <div key={k}><dt className="text-[13px] text-muted">{k}</dt><dd className="font-semibold">{v}</dd></div>)}</dl>
        <Scroll><table className="tbl"><thead><tr><th>Target</th><th>Every</th><th>Next</th><th>Last success</th><th>Took</th><th>Last problem</th></tr></thead><tbody>
          {q.data.jobs.map((j) => <tr key={j.id}><td><Link className="font-semibold hover:underline" to={`/${j.target_type === "device" ? "devices" : "checks"}/${j.target_id}`}>{j.name}</Link></td><td className="whitespace-nowrap">{j.interval_seconds} s</td>
            <td className="whitespace-nowrap">{j.running ? "Running now" : !j.next_run_at ? "On request" : new Date(j.next_run_at).toLocaleTimeString("en-GB")}</td><td className="whitespace-nowrap">{when(j.last_success_at)}{j.stale && <span className="block text-[13px]"><State value="STALE" /></span>}</td><td className="font-mono text-[13px] whitespace-nowrap">{j.duration_ms == null ? "" : ms(j.duration_ms)}</td>
            <td className="min-w-56 text-[13px]">{j.last_error}{j.consecutive_failures > 1 && <span className="block text-muted">{j.consecutive_failures} failures in a row</span>}</td></tr>)}</tbody></table></Scroll></>}
    </Page>
  );
}
