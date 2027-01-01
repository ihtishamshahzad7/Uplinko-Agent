import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { activity, api, when, type Row } from "../api";
import { useCanEdit } from "../ctx";
import { custom, CustomList, RecordForm, type F, type Values } from "../RecordForm";
import { Button, Empty, ErrorNote, Loading, Modal, Note, Page, Scroll } from "../ui";

const PERMS: [string, string][] = [["records.write", "Add and edit its information"], ["groups.manage", "Create networks"], ["monitoring.manage", "Change monitoring settings"], ["alerts.ack", "Acknowledge alerts"], ["assistant.use", "Use the AI assistant and voice"], ["secrets.use", "Use the encrypted secret store"]];
const FIELDS: F[] = [
  { key: "name", label: "Client name", required: true }, { key: "contact_name", label: "Contact person" }, { key: "email", label: "E-mail" }, { key: "phone", label: "Phone" },
  { key: "permissions", label: "The client may", type: "multi", options: PERMS, hint: "Reading its own information is always allowed." },
  { key: "max_devices", label: "Device limit", type: "number", required: true }, { key: "max_storage_mb", label: "Document storage (MB)", type: "number", required: true },
  { key: "internal_notes", label: "Internal notes", type: "area", hint: "Never shown to the client." }];
const STATUS: Record<string, [string, string]> = { active: ["Active", "text-live"], suspended: ["Suspended", "text-stale"], disabled: ["Disabled", "text-down"] };
export const AccountStatus = ({ value }: { value: string }) => <span className={`font-medium ${STATUS[value][1]}`}>{STATUS[value][0]}</span>;

function Password({ value, onClose }: { value: { username: string; password: string }; onClose: () => void }) {
  const [copied, setCopied] = useState(false), text = `Address: ${location.origin}\nUsername: ${value.username}\nPassword: ${value.password}`;
  return (
    <Modal title="Sign-in details" onClose={onClose}>
      <div className="flex flex-col gap-4"><p>Give these to the client. The password is shown only now and must be changed at the first sign-in.</p>
        <pre className="input font-mono whitespace-pre-wrap select-all">{text}</pre>
        <div className="flex justify-end gap-2"><Button onClick={() => navigator.clipboard?.writeText(text).then(() => setCopied(true), () => undefined)}>{copied ? "Copied" : "Copy"}</Button><Button kind="main" onClick={onClose}>Done</Button></div></div>
    </Modal>
  );
}

export function Accounts() {
  const q = useQuery({ queryKey: ["tenants"], queryFn: () => api<Row[]>("/tenants"), refetchInterval: 30_000 }), [add, setAdd] = useState(false), [pw, setPw] = useState<{ username: string; password: string } | null>(null);
  return (
    <Page title="Client accounts" intro="Each client signs in at this address and sees only its own workspace. Monitoring runs here, also when nobody is signed in." actions={<Button kind="main" onClick={() => setAdd(true)}>Create client account</Button>}>
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No client accounts yet.</Empty> : <Scroll><table className="tbl"><thead><tr><th>Client</th><th>Status</th><th>Sign-in</th><th>Customers</th><th>Devices</th><th>Open alerts</th><th>Last sign-in</th></tr></thead><tbody>
        {q.data.map((t) => <tr key={t.id}><td><Link className="font-semibold hover:underline" to={`/accounts/${t.id}`}>{t.name}</Link>{t.waiting_networks > 0 && <span className="block text-[13px] text-stale">{t.waiting_networks} networks wait for approval</span>}</td><td><AccountStatus value={t.status} /></td><td className="font-mono text-[13px]">{t.logins.map((l: Row) => l.username).join(", ")}</td><td className="font-mono">{t.clients}</td><td className="font-mono">{t.devices}</td><td className="font-mono">{t.open_alerts}</td>
          <td>{when(t.logins.map((l: Row) => l.last_login_at).filter(Boolean).sort().at(-1))}</td></tr>)}</tbody></table></Scroll>}
      {add && <RecordForm title="Create client account" action="Create account" initial={{ permissions: PERMS.map((p) => p[0]), max_devices: 200, max_storage_mb: 200 }} onClose={() => setAdd(false)}
        fields={[FIELDS[0], { key: "username", label: "Username", required: true, hint: "Letters, digits, dot, dash or underscore. Unique on this server." }, { key: "password", label: "Temporary password", type: "password", nullable: true, hint: "Leave empty to generate a strong one." }, ...FIELDS.slice(1)]}
        submit={(b) => api("/tenants", { body: b })} onDone={(r) => { const x = r as { username: string; password: string | null }; if (x.password) setPw(x as { username: string; password: string }); }} />}
      {pw && <Password value={pw} onClose={() => setPw(null)} />}
    </Page>
  );
}

export function AccountDetail() {
  const id = Number(useParams().id), qc = useQueryClient(), nav = useNavigate(), [reset, setReset] = useState<Row | null>(null), [mode, setMode] = useState(""), [pw, setPw] = useState<{ username: string; password: string } | null>(null), [error, setError] = useState<unknown>(), [grp, setGrp] = useState<Row | null>(null);
  const q = useQuery({ queryKey: ["tenant", id], queryFn: () => api<Row>(`/tenants/${id}`) }), log = useQuery({ queryKey: ["tenant-log", id], queryFn: () => api<Row[]>(`/tenants/${id}/activity`) });
  if (q.isPending) return <Loading />;
  if (!q.data) return <Page title="Client account"><ErrorNote error={q.error} /></Page>;
  const t = q.data, run = async (f: () => Promise<unknown>) => { setError(undefined); try { return await f(); } catch (e) { setError(e); } finally { qc.invalidateQueries(); } };
  const status = (s: string) => run(() => api(`/tenants/${id}/status`, { body: { status: s } }));
  return (
    <Page title={t.name} intro={[t.contact_name, t.email, t.phone].filter(Boolean).join(", ")} actions={<>{t.status === "active" ? <><Button onClick={() => setMode("suspend")}>Suspend</Button><Button kind="danger" onClick={() => setMode("disable")}>Disable</Button></> : <Button onClick={() => status("active")}>Activate</Button>}<Button kind="main" onClick={() => setMode("edit")}>Edit account</Button></>}>
      <ErrorNote error={error} />
      {t.status !== "active" && <Note tone="warn">{t.status === "suspended" ? "Suspended: nobody can sign in; monitoring continues." : "Disabled: nobody can sign in and nothing is monitored."} {t.status_reason}</Note>}
      <dl className="panel grid gap-x-8 gap-y-3 p-4 sm:grid-cols-3 lg:grid-cols-5">{([["Status", <AccountStatus value={t.status} />], ["Customers", t.counts.customers], ["Transmissions", t.counts.transmissions], ["Devices", `${t.counts.devices} of ${t.max_devices}`], ["Open alerts", t.counts.open_alerts], ["Incidents", t.counts.incidents], ["Open reminders", t.counts.reminders], ["Documents", `${t.counts.documents}, ${t.storage_mb} of ${t.max_storage_mb} MB`], ["Created", when(t.created_at)]] as const).map(([k, v]) => <div key={k}><dt className="text-[13px] text-muted">{k}</dt><dd>{v}</dd></div>)}</dl>
      <CustomList value={t.custom} />
      <section className="flex flex-col gap-2"><div className="flex items-center justify-between gap-3"><h2>Sign-ins</h2><Button onClick={() => setMode("login")}>Add sign-in</Button></div>
        <Scroll><table className="tbl"><tbody>{t.logins.map((l: Row) => <tr key={l.id}><td className="font-mono">{l.username}<span className="block font-sans text-[13px] text-muted">{l.full_name}</span></td><td>{l.is_active ? (l.must_change_password ? "Temporary password not changed yet" : "Can sign in") : "Blocked"}</td><td className="text-muted">Last sign-in {when(l.last_login_at)}</td>
          <td className="text-right whitespace-nowrap">{l.two_factor && <Button kind="quiet" onClick={() => setReset(l)}>Reset two-factor</Button>}<Button kind="quiet" onClick={async () => { const r = await run(() => api(`/tenants/${id}/logins/${l.id}/reset-password`, { method: "POST" })); if (r) setPw(r as { username: string; password: string }); }}>Reset password</Button><Button kind="quiet" onClick={() => run(() => api(`/tenants/${id}/logins/${l.id}/active?active=${!l.is_active}`, { method: "POST" }))}>{l.is_active ? "Block" : "Unblock"}</Button></td></tr>)}</tbody></table></Scroll></section>
      <section className="flex flex-col gap-2"><h2>Networks</h2><p className="text-muted">The server contacts devices only inside approved addresses.</p>
        <Scroll><table className="tbl"><tbody>{t.groups.map((g: Row) => <tr key={g.id}><td className="font-semibold">{g.name}</td><td className="font-mono text-[13px]">{g.authorized_networks.join(", ") || <span className="font-sans text-muted">Nothing approved</span>}{g.requested_networks.length > 0 && <span className="block font-sans text-stale">Requested: <span className="font-mono">{g.requested_networks.join(", ")}</span></span>}</td><td className="text-right"><Button kind={g.requested_networks.length ? "main" : "quiet"} onClick={() => { setGrp(g); setMode("nets"); }}>{g.requested_networks.length ? "Review request" : "Edit addresses"}</Button></td></tr>)}</tbody></table></Scroll></section>
      <section className="flex flex-col gap-2"><h2>Activity</h2>{log.data?.length ? <Scroll><table className="tbl"><tbody>{log.data.map((a) => <tr key={a.id}><td className="whitespace-nowrap">{when(a.created_at)}</td><td>{a.username}</td><td>{activity(a)}</td><td className="text-[13px] text-muted">{a.detail.filename ?? a.detail.name ?? a.detail.after?.name ?? a.detail.after?.title ?? a.detail.new ?? a.detail.ip ?? ""}</td></tr>)}</tbody></table></Scroll> : <p className="text-muted">Nothing yet.</p>}</section>
      {t.status === "disabled" && <Button kind="danger" className="self-start" onClick={() => setMode("delete")}>Delete account and all its data</Button>}
      {reset && <RecordForm title={`Turn two-factor sign-in of ${reset.username} off?`} action="Turn off" initial={{}} onClose={() => setReset(null)} submit={(b) => api(`/users/${reset.id}/two-factor/reset`, { body: b })} fields={[{ key: "password", label: "Your password", type: "password", required: true, hint: "Only if the person lost the phone. Make sure that it is really this person who asks. All sessions end." }]} />}
      {mode === "edit" && <RecordForm title="Edit account" fields={FIELDS} initial={t} onClose={() => setMode("")} submit={(b) => api(`/tenants/${id}`, { method: "PUT", body: b })} />}
      {(mode === "suspend" || mode === "disable") && <RecordForm title={mode === "suspend" ? `Suspend ${t.name}?` : `Disable ${t.name}?`} action={mode === "suspend" ? "Suspend" : "Disable"} initial={{}} onClose={() => setMode("")} submit={(b) => api(`/tenants/${id}/status`, { body: { status: mode === "suspend" ? "suspended" : "disabled", ...b } })}
        fields={[{ key: "reason", label: "Reason shown to the client", hint: mode === "suspend" ? "Open sessions end at once. Monitoring and reminders continue." : "Open sessions end at once and monitoring stops. All data is kept." }]} />}
      {mode === "login" && <RecordForm title="Add sign-in" initial={{}} onClose={() => setMode("")} submit={(b) => api(`/tenants/${id}/logins`, { body: b })} onDone={(r) => { const x = r as { username: string; password: string | null }; if (x.password) setPw(x as { username: string; password: string }); }} fields={[{ key: "username", label: "Username", required: true }, { key: "full_name", label: "Full name" }, { key: "password", label: "Temporary password", type: "password", nullable: true, hint: "Leave empty to generate a strong one." }]} />}
      {mode === "nets" && grp && <RecordForm title={`Addresses of ${grp.name}`} action="Approve" initial={{ networks: [...grp.authorized_networks, ...grp.requested_networks], telnet_networks: grp.telnet_networks }} onClose={() => setMode("")} submit={(b) => api(`/tenants/${id}/groups/${grp.id}/networks?allow_overlap=${b.allow_overlap}`, { method: "PUT", body: { networks: b.networks, telnet_networks: b.telnet_networks } })}
        fields={[{ key: "networks", label: "The server may contact", type: "lines", mono: true, hint: "Remove a line to refuse it. Make sure these addresses really belong to this client." }, { key: "telnet_networks", label: "Isolated networks where Telnet is tolerated", type: "lines", mono: true, hint: "Leave empty unless an old device supports nothing else. Private networks only, at most /20. Each device needs its own approval too." }, { key: "allow_overlap", label: "Accept an overlap with another account", type: "check", hint: "Only if both really share these addresses." }]} />}
      {mode === "delete" && <RecordForm title="Delete this account?" action="Delete for ever" initial={{}} onClose={() => setMode("")} submit={(b) => api(`/tenants/${id}/delete`, { body: b })} onDone={() => nav("/accounts")} fields={[{ key: "name", label: `Type ${t.name} to confirm`, required: true, hint: "All its networks, records, documents and secrets are deleted. Only a backup can bring them back." }]} />}
      {pw && <Password value={pw} onClose={() => setPw(null)} />}
    </Page>
  );
}

export function OurAccount() {
  const q = useQuery({ queryKey: ["workspace"], queryFn: () => api<Values>("/workspace") }), log = useQuery({ queryKey: ["workspace-log"], queryFn: () => api<Row[]>("/workspace/activity") }), [edit, setEdit] = useState(false), can = useCanEdit();
  if (!q.data) return q.isPending ? <Loading /> : <ErrorNote error={q.error} />;
  const t = q.data;
  return (
    <Page title={t.name} intro="Information about your organization. It is stored on the central server and visible only to your account and the server administrator." actions={can && <Button kind="main" onClick={() => setEdit(true)}>Edit</Button>}>
      <dl className="panel grid gap-x-8 gap-y-3 p-4 sm:grid-cols-2 lg:grid-cols-3">{([["Contact person", t.contact_name], ["E-mail", t.email], ["Phone", t.phone], ["Address", t.address], ["Devices", `${t.devices} of ${t.max_devices}`], ["Documents", `${t.storage_mb} of ${t.max_storage_mb} MB`], ["Assistant chats", t.save_conversations ? "Saved for the person who had them" : "Not saved"]] as const).map(([k, v]) => <div key={k}><dt className="text-[13px] text-muted">{k}</dt><dd className="break-words whitespace-pre-wrap">{v || "not entered"}</dd></div>)}</dl>
      {t.about && <p className="max-w-[75ch] whitespace-pre-wrap">{t.about}</p>}<CustomList value={t.custom} />
      <section className="flex flex-col gap-2"><h2>Activity of this account</h2>{log.data && <Scroll><table className="tbl"><tbody>{log.data.map((a) => <tr key={a.id}><td className="whitespace-nowrap">{when(a.created_at)}</td><td>{a.username}</td><td>{activity(a)}</td></tr>)}</tbody></table></Scroll>}</section>
      {edit && <RecordForm title="Our account" initial={t} onClose={() => setEdit(false)} submit={(b) => api("/workspace", { method: "PUT", body: b })} fields={[{ key: "contact_name", label: "Contact person" }, { key: "email", label: "E-mail" }, { key: "phone", label: "Phone" }, { key: "address", label: "Address", type: "area" }, { key: "about", label: "About", type: "area" }, { key: "save_conversations", label: "Save assistant chats", type: "check", hint: "Turning this off affects new chats. Saved ones can be deleted on the assistant page." }, custom]} />}
    </Page>
  );
}
