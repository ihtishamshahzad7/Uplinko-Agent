import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api, when, type Row } from "../api";
import { useApp, useCanEdit, useGroupQuery } from "../ctx";
import { custom, CustomList, RecordForm, saveRecord, type F, type Values } from "../RecordForm";
import { Button, Confirm, Empty, ErrorNote, Loading, Modal, Note, Page, Scroll, Severity } from "../ui";

const opts = (r?: Row[]) => r?.map((x) => [x.id, x.name] as [number, string]);
/** Fields that link a record to a customer or a device. */
function useLinks(): F[] {
  const c = useGroupQuery("/clients"), d = useGroupQuery("/devices");
  return [{ key: "client_id", label: "Customer or branch", type: "select", options: opts(c.data), nullable: true }, { key: "device_id", label: "Device", type: "select", options: opts(d.data), nullable: true }];
}
const useRefresh = () => { const qc = useQueryClient(); return () => qc.invalidateQueries(); };

function Actions({ onEdit, onDelete }: { onEdit: () => void; onDelete: () => void }) {
  return <span className="whitespace-nowrap"><Button kind="quiet" onClick={onEdit}>Edit</Button><Button kind="quiet" onClick={onDelete}>Delete</Button></span>;
}

export function Addressing() {
  const gid = useApp().group!.id, can = useCanEdit(), refresh = useRefresh(), lans = useGroupQuery("/lans"), vlans = useGroupQuery<Values[]>("/vlans"), services = useGroupQuery("/services"), locs = useGroupQuery("/locations"), devices = useGroupQuery("/devices");
  const [form, setForm] = useState<{ kind: "lan" | "vlan" | "service"; row: Values } | null>(null), [del, setDel] = useState<{ path: string; name: string } | null>(null);
  const head = (title: string, kind: "lan" | "vlan" | "service", text: string) => <div className="flex items-center justify-between gap-3"><h2>{title}</h2>{can && <Button onClick={() => setForm({ kind, row: {} })}>{text}</Button>}</div>;
  const none = (t: string) => <p className="text-muted">{t}</p>;
  return (
    <Page title="LANs, VLANs and services" intro="Subnets, VLANs and the services that run in them. Entries from transmission plans and from devices appear here too.">
      <ErrorNote error={lans.error ?? vlans.error ?? services.error} />
      <section className="flex flex-col gap-2">{head("LANs and subnets", "lan", "Add LAN")}{lans.data?.length ? <Scroll><table className="tbl"><tbody>{lans.data.map((l) => <tr key={l.id}><td className="font-mono">{l.cidr}</td><td>{l.name}<CustomList value={l.custom} /></td><td className="text-muted">{locs.data?.find((x) => x.id === l.location_id)?.name}</td><td className="text-right">{can && <Actions onEdit={() => setForm({ kind: "lan", row: l })} onDelete={() => setDel({ path: `/lans/${l.id}`, name: l.cidr })} />}</td></tr>)}</tbody></table></Scroll> : none("No LANs yet.")}</section>
      <section className="flex flex-col gap-2">{head("VLANs", "vlan", "Add VLAN")}{vlans.data?.length ? <Scroll><table className="tbl"><tbody>{vlans.data.map((v) => <tr key={v.vid}><td className="font-mono">{v.vid}</td><td>{v.name}<CustomList value={v.custom} /></td><td className="text-[13px] text-muted">{v.devices.length ? `Configured on ${v.devices.join(", ")}` : "Not seen on a device yet"}</td><td className="text-right">{can && (v.recorded ? <Actions onEdit={() => setForm({ kind: "vlan", row: v })} onDelete={() => setDel({ path: `/vlans/${v.vid}?group_id=${gid}`, name: `VLAN ${v.vid}` })} /> : <Button kind="quiet" onClick={() => setForm({ kind: "vlan", row: v })}>Describe</Button>)}</td></tr>)}</tbody></table></Scroll> : none("No VLANs yet.")}</section>
      <section className="flex flex-col gap-2">{head("Network services", "service", "Add service")}{services.data?.length ? <Scroll><table className="tbl"><tbody>{services.data.map((s) => <tr key={s.id}><td className="font-semibold">{s.name}<span className="block text-[13px] font-normal text-muted">{s.kind}</span></td><td className="font-mono text-[13px]">{s.address}{s.port && `, port ${s.port}`}</td><td>{s.notes}<CustomList value={s.custom} /></td><td className="text-right">{can && <Actions onEdit={() => setForm({ kind: "service", row: s })} onDelete={() => setDel({ path: `/services/${s.id}`, name: s.name })} />}</td></tr>)}</tbody></table></Scroll> : none("No services yet, such as DNS, RADIUS, NTP or a PBX.")}</section>
      {form?.kind === "lan" && <RecordForm title={form.row.id ? "Edit LAN" : "Add LAN"} initial={form.row} onClose={() => setForm(null)} submit={saveRecord("/lans", gid, form.row.id)} fields={[{ key: "cidr", label: "Network", required: true, mono: true, hint: "Such as 10.20.0.0/24" }, { key: "name", label: "Name" }, { key: "location_id", label: "Location", type: "select", options: opts(locs.data), nullable: true }, custom]} />}
      {form?.kind === "vlan" && <RecordForm title={form.row.vid ? `VLAN ${form.row.vid}` : "Add VLAN"} initial={form.row} onClose={() => setForm(null)} submit={(v) => api(`/vlans?group_id=${gid}`, { body: { ...v, vid: form.row.vid ?? v.vid } })} fields={[...(form.row.vid ? [] : [{ key: "vid", label: "VLAN number", type: "number" as const, required: true }]), { key: "name", label: "Name" }, custom]} />}
      {form?.kind === "service" && <RecordForm title={form.row.id ? "Edit service" : "Add service"} initial={form.row} onClose={() => setForm(null)} submit={saveRecord("/services", gid, form.row.id)} fields={[{ key: "name", label: "Name", required: true }, { key: "kind", label: "Type", hint: "Such as DNS, RADIUS, PBX, web server" }, { key: "address", label: "Address or host name", mono: true }, { key: "port", label: "Port", mono: true }, { key: "lan_id", label: "LAN", type: "select", options: lans.data?.map((l) => [l.id, l.cidr]), nullable: true }, { key: "device_id", label: "Device", type: "select", options: opts(devices.data), nullable: true }, { key: "notes", label: "Notes", type: "area" }, custom]} />}
      {del && <Confirm title={`Delete ${del.name}?`} text="The change history keeps a copy of the record." action="Delete" onClose={() => setDel(null)} onYes={async () => { await api(del.path, { method: "DELETE" }); refresh(); }} />}
    </Page>
  );
}

export function Notes() {
  const gid = useApp().group!.id, can = useCanEdit(), refresh = useRefresh(), notes = useGroupQuery("/notes"), docs = useGroupQuery("/documents"), links = useLinks(), file = useRef<HTMLInputElement>(null);
  const [q, setQ] = useState(""), [form, setForm] = useState<Values | null>(null), [del, setDel] = useState<{ path: string; name: string } | null>(null);
  const found = useGroupQuery<Row[]>(`/information?q=${encodeURIComponent(q.trim())}`, { enabled: q.trim().length > 1 });
  const upload = useMutation({ mutationFn: (f: File) => { const d = new FormData(); d.append("file", f); return api<{ warning?: string }>(`/documents?group_id=${gid}`, { form: d }); }, onSuccess: refresh });
  return (
    <Page title="Notes and documents" intro="Anything worth keeping. The assistant can find it again when you ask." actions={can && <><Button disabled={upload.isPending} onClick={() => file.current?.click()}>{upload.isPending ? "Uploading…" : "Upload document"}</Button><Button kind="main" onClick={() => setForm({})}>Write note</Button></>}>
      <input ref={file} type="file" hidden aria-label="Document" onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
      <input className="input max-w-md" type="search" aria-label="Search notes, documents, incidents and services" placeholder="Search notes, documents, incidents, services" value={q} onChange={(e) => setQ(e.target.value)} />
      <ErrorNote error={upload.error ?? notes.error ?? docs.error} />{upload.data?.warning && <Note tone="warn">{upload.data.warning}</Note>}
      {q.trim().length > 1 ? (found.data?.length ? <ul className="panel divide-y divide-line">{found.data.map((r) => <li key={r.kind + r.id} className="px-4 py-3"><p className="font-semibold">{r.title} <span className="font-normal text-muted">{r.kind}, {when(r.date)}</span></p><p className="text-[13px] whitespace-pre-wrap">{r.text}</p></li>)}</ul> : <p className="text-muted">{found.isPending ? "Searching…" : "Nothing found."}</p>) : (
        <>
          {notes.isPending ? <Loading /> : notes.data?.length ? <ul className="grid gap-3 md:grid-cols-2">{notes.data.map((n) => <li key={n.id} className="panel flex flex-col gap-2 p-4"><div className="flex items-start justify-between gap-3"><h2>{n.title}</h2>{can && <Actions onEdit={() => setForm(n)} onDelete={() => setDel({ path: `/notes/${n.id}`, name: n.title })} />}</div><p dir="auto" className="whitespace-pre-wrap">{n.body}</p><CustomList value={n.custom} /><p className="mt-auto text-[13px] text-muted">{[...n.tags, `changed ${when(n.updated_at)}`].join(", ")}</p></li>)}</ul> : <Empty>No notes yet.</Empty>}
          <section className="flex flex-col gap-2"><h2>Documents</h2>{docs.data?.length ? <Scroll><table className="tbl"><tbody>{docs.data.map((d) => <tr key={d.id}><td><a className="font-semibold hover:underline" href={`/api/documents/${d.id}/download`}>{d.filename}</a></td><td className="text-muted">{d.size > 1048576 ? `${(d.size / 1048576).toFixed(1)} MB` : `${Math.ceil(d.size / 1024)} KB`}</td><td className="text-muted">{when(d.created_at)}</td><td className="text-right">{can && <Button kind="quiet" onClick={() => setDel({ path: `/documents/${d.id}`, name: d.filename })}>Delete</Button>}</td></tr>)}</tbody></table></Scroll> : <p className="text-muted">No documents yet. Up to 10 MB each; the text of plain-text and Excel files can be searched.</p>}</section>
        </>)}
      {form && <RecordForm title={form.id ? "Edit note" : "Write note"} initial={form} onClose={() => setForm(null)} submit={saveRecord("/notes", gid, form.id)} fields={[{ key: "title", label: "Title", required: true }, { key: "body", label: "Text", type: "area" }, { key: "tags", label: "Tags", type: "tags", hint: "Separated by commas" }, ...links, custom]} />}
      {del && <Confirm title={`Delete ${del.name}?`} text={del.path.startsWith("/documents") ? "The file is deleted for ever." : "The change history keeps a copy of the text."} action="Delete" onClose={() => setDel(null)} onYes={async () => { await api(del.path, { method: "DELETE" }); refresh(); }} />}
    </Page>
  );
}

const INC: Record<string, string> = { open: "Open", investigating: "Investigating", resolved: "Resolved" };

export function Incidents() {
  const gid = useApp().group!.id, can = useCanEdit(), refresh = useRefresh(), q = useGroupQuery("/incidents"), links = useLinks(), [form, setForm] = useState<Values | null>(null), [upd, setUpd] = useState<Row | null>(null), [del, setDel] = useState<Row | null>(null), [all, setAll] = useState(false);
  const rows = q.data?.filter((i) => all || i.status !== "resolved"), done = (q.data?.length ?? 0) - (q.data?.filter((i) => i.status !== "resolved").length ?? 0);
  return (
    <Page title="Incidents" intro="What happened, when, and what was done about it." actions={can && <Button kind="main" onClick={() => setForm({ severity: "minor", status: "open", occurred_at: new Date().toISOString() })}>Report incident</Button>}>
      <ErrorNote error={q.error} />
      {done > 0 && <label className="flex items-center gap-2"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />Show {done} resolved</label>}
      {q.isPending ? <Loading /> : !rows?.length ? <Empty>{done ? "No open incidents." : "No incidents reported yet."}</Empty> : <ul className="flex flex-col gap-3">{rows.map((i) => <li key={i.id} className="panel flex flex-col gap-2 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3"><h2 className="flex flex-wrap items-center gap-2"><Severity value={i.severity} />{i.title}</h2>{can && <span className="flex flex-wrap"><Button kind="quiet" onClick={() => setUpd(i)}>Add update</Button><Actions onEdit={() => setForm(i)} onDelete={() => setDel(i)} /></span>}</div>
        <p className="text-[13px] text-muted">{INC[i.status]}, happened {when(i.occurred_at)}{i.resolved_at && `, resolved ${when(i.resolved_at)}`}</p>{i.description && <p dir="auto" className="max-w-[80ch] whitespace-pre-wrap">{i.description}</p>}<CustomList value={i.custom} />
        {i.updates.length > 0 && <ol className="border-l-2 border-line pl-3 text-[13px]">{i.updates.map((u: Values, n: number) => <li key={n}><span className="text-muted">{when(u.at)}, {u.author}:</span> {u.text}</li>)}</ol>}</li>)}</ul>}
      {form && <RecordForm title={form.id ? "Edit incident" : "Report incident"} initial={form} onClose={() => setForm(null)} submit={saveRecord("/incidents", gid, form.id)} fields={[{ key: "title", label: "What happened", required: true }, { key: "description", label: "Details", type: "area" }, { key: "occurred_at", label: "When", type: "datetime" }, { key: "severity", label: "Severity", type: "select", options: [["minor", "Minor"], ["major", "Major"], ["critical", "Critical"]] }, { key: "status", label: "Status", type: "select", options: Object.entries(INC) }, ...links, custom]} />}
      {upd && <RecordForm title={`Update: ${upd.title}`} action="Add update" initial={{}} onClose={() => setUpd(null)} submit={(b) => api(`/incidents/${upd.id}/updates`, { body: b })} fields={[{ key: "text", label: "What was done or found", type: "area", required: true }]} />}
      {del && <Confirm title={`Delete ${del.title}?`} text="To close an incident, set it to resolved instead. Deleting removes it from the history that the assistant can use." action="Delete incident" onClose={() => setDel(null)} onYes={async () => { await api(`/incidents/${del.id}`, { method: "DELETE" }); refresh(); }} />}
    </Page>
  );
}

const KIND: [string, string][] = [["task", "Task"], ["transmission_review", "Transmission review"], ["maintenance", "Device maintenance"], ["expiry", "Expiring record or certificate"], ["incident_follow_up", "Incident follow-up"], ["pending_information", "Pending information"]];
const REPEAT: [string, string][] = [["none", "Once"], ["daily", "Every day"], ["weekly", "Every week"], ["monthly", "Every month"], ["yearly", "Every year"]];

export function Reminders() {
  const gid = useApp().group!.id, can = useCanEdit(), refresh = useRefresh(), q = useGroupQuery("/reminders", { refetch: 60_000 }), inc = useGroupQuery("/incidents"), links = useLinks(), [form, setForm] = useState<Values | null>(null), [del, setDel] = useState<Row | null>(null), [all, setAll] = useState(false);
  const act = useMutation({ mutationFn: ({ id, a }: { id: number; a: string }) => api(`/reminders/${id}/${a}`, { method: "POST" }), onSuccess: refresh });
  const seen = useMutation({ mutationFn: () => api(`/reminder-notifications/seen?group_id=${gid}`, { method: "POST" }), onSuccess: refresh });
  const open = q.data?.filter((r) => ["due", "pending"].includes(r.status)) ?? [], rows = all ? q.data : open;
  const tomorrow = () => { const d = new Date(); d.setDate(d.getDate() + 1); d.setHours(9, 0, 0, 0); return d.toISOString(); };
  return (
    <Page title="Reminders" intro="The server watches the dates, also when your computer is off. A reminder that stays open is repeated once a day." actions={can && <><Button disabled={seen.isPending} onClick={() => seen.mutate()}>Mark notifications as seen</Button><Button kind="main" onClick={() => setForm({ kind: "task", repeat: "none", due_at: tomorrow() })}>Add reminder</Button></>}>
      <ErrorNote error={q.error ?? act.error} />
      {(q.data?.length ?? 0) > open.length && <label className="flex items-center gap-2"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />Show done and cancelled</label>}
      {q.isPending ? <Loading /> : !rows?.length ? <Empty>No open reminders.</Empty> : <ul className="flex flex-col gap-3">{rows.map((r) => <li key={r.id} className={`panel flex flex-col gap-2 p-4 ${r.status === "due" ? "border-ink" : ""}`}>
        <div className="flex flex-wrap items-start justify-between gap-3"><div><h2>{r.title}</h2><p className={r.status === "due" ? "font-medium text-down" : "text-muted"}>{r.status === "done" ? `Done ${when(r.completed_at)} by ${r.completed_by}` : r.status === "cancelled" ? "Cancelled" : `${r.status === "due" ? "Due since" : "Due"} ${new Date(r.due_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })}`}{r.repeat !== "none" && `, ${REPEAT.find((x) => x[0] === r.repeat)![1].toLowerCase()}`}</p></div>
          {can && <span className="flex flex-wrap">{open.includes(r) && <><Button onClick={() => act.mutate({ id: r.id, a: "done" })}>Done</Button><Button kind="quiet" onClick={() => act.mutate({ id: r.id, a: "snooze" })}>One day later</Button></>}<Actions onEdit={() => setForm(r)} onDelete={() => setDel(r)} /></span>}</div>
        <p className="text-[13px] text-muted">{KIND.find((k) => k[0] === r.kind)?.[1]}</p>{r.description && <p dir="auto" className="whitespace-pre-wrap">{r.description}</p>}<CustomList value={r.custom} />
        {r.notifications.length > 0 && <details className="text-[13px]"><summary className="text-muted">{r.notifications.length === 1 ? "1 notification" : `${r.notifications.length} notifications`}</summary><ul>{r.notifications.map((n: Values, i: number) => <li key={i}>{when(n.at)}{n.seen_at ? `, seen ${when(n.seen_at)} by ${n.seen_by}` : ", not seen yet"}</li>)}</ul></details>}</li>)}</ul>}
      {form && <RecordForm title={form.id ? "Edit reminder" : "Add reminder"} initial={form} onClose={() => setForm(null)} submit={saveRecord("/reminders", gid, form.id)} fields={[{ key: "title", label: "Remind me to", required: true }, { key: "due_at", label: "When", type: "datetime", required: true }, { key: "repeat", label: "Repeat", type: "select", options: REPEAT }, { key: "kind", label: "Type", type: "select", options: KIND }, { key: "description", label: "Details", type: "area" }, ...links, { key: "incident_id", label: "Incident", type: "select", options: inc.data?.map((i) => [i.id, i.title]), nullable: true }, custom]} />}
      {del && <Confirm title={`Delete ${del.title}?`} text="Its notification history is deleted too." action="Delete reminder" onClose={() => setDel(null)} onYes={async () => { await api(`/reminders/${del.id}`, { method: "DELETE" }); refresh(); }} />}
    </Page>
  );
}

const SECRET: [string, string][] = [["wireguard_private_key", "WireGuard private key"], ["wireguard_preshared_key", "WireGuard preshared key"], ["password", "Password"], ["snmp_community", "SNMP community"], ["certificate_key", "Certificate key"], ["other", "Other"]];

export function Secrets() {
  const gid = useApp().group!.id, refresh = useRefresh(), q = useGroupQuery("/secrets"), [form, setForm] = useState<Values | null>(null), [ask, setAsk] = useState<Row | null>(null), [shown, setShown] = useState<{ name: string; value: string } | null>(null), [del, setDel] = useState<Row | null>(null);
  return (
    <Page title="Secrets" intro="Encrypted on the server. The assistant, searches, logs and exports never contain them. Viewing one needs your password and is written to the history." actions={<Button kind="main" onClick={() => setForm({ kind: "wireguard_private_key" })}>Store secret</Button>}>
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No secrets stored yet.</Empty> : <Scroll><table className="tbl"><thead><tr><th>Name</th><th>Type</th><th>Username</th><th>Last viewed</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{q.data.map((s) => <tr key={s.id}><td className="font-semibold">{s.name}</td><td>{SECRET.find((k) => k[0] === s.kind)?.[1]}</td><td className="font-mono text-[13px]">{s.username}</td><td>{when(s.last_viewed_at)}</td><td className="text-right whitespace-nowrap"><Button kind="quiet" onClick={() => setAsk(s)}>View</Button><Actions onEdit={() => setForm(s)} onDelete={() => setDel(s)} /></td></tr>)}</tbody></table></Scroll>}
      {form && <RecordForm title={form.id ? "Edit secret" : "Store secret"} initial={form} onClose={() => setForm(null)} submit={saveRecord("/secrets", gid, form.id)} fields={[{ key: "name", label: "Name", required: true, hint: "Do not write the secret itself here." }, { key: "kind", label: "Type", type: "select", options: SECRET }, { key: "username", label: "Username, if any" }, { key: "secret", label: "Secret", type: "password", nullable: true, required: !form.id, hint: form.id ? "Leave empty to keep the stored one." : undefined }]} />}
      {ask && <RecordForm title={`View ${ask.name}`} action="View" initial={{}} onClose={() => setAsk(null)} submit={(b) => api(`/secrets/${ask.id}/view`, { body: b })} onDone={(r) => setShown({ name: ask.name, value: (r as { value: string }).value })} fields={[{ key: "password", label: "Your password", type: "password", required: true }]} />}
      {shown && <Modal title={shown.name} onClose={() => setShown(null)}><pre className="input font-mono break-all whitespace-pre-wrap select-all">{shown.value}</pre></Modal>}
      {del && <Confirm title={`Delete ${del.name}?`} text="The secret cannot be recovered afterwards, except from a server backup." action="Delete secret" onClose={() => setDel(null)} onYes={async () => { await api(`/secrets/${del.id}`, { method: "DELETE" }); refresh(); }} />}
    </Page>
  );
}
