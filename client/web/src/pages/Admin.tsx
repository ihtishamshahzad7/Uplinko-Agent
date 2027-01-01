import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, when, type Row, type User } from "../api";
import { useApp, useCan, useCanEdit, useGroupQuery } from "../ctx";
import { custom, RecordForm, saveRecord } from "../RecordForm";
import { Button, Confirm, Empty, ErrorNote, Loading, Page, Scroll } from "../ui";

export function Groups() {
  const { groups, user, setGroup } = useApp(), qc = useQueryClient(), can = useCan("groups.manage"), mine = user.tenant_id !== null;
  const [edit, setEdit] = useState<Partial<Row> | null>(null), [del, setDel] = useState<Row | null>(null);
  const shown = groups.filter((g) => mine || g.tenant_id === null || user.role !== "admin");
  return (
    <Page title="Networks" intro={mine ? "Split your information into separate networks if you have more than one." : "Networks that your own team runs. The networks of client accounts are managed under Client accounts."} actions={can && <Button kind="main" onClick={() => setEdit({})}>Add network</Button>}>
      {!shown.length ? <Empty>No networks yet.</Empty> : <Scroll><table className="tbl"><thead><tr><th>Network</th><th>Customers</th><th>Devices</th><th>Addresses the server may contact</th>{can && <th><span className="sr-only">Actions</span></th>}</tr></thead><tbody>
        {shown.map((g) => <tr key={g.id}><td className="font-semibold">{g.name}<span className="block text-[13px] font-normal text-muted">{[g.tenant, g.description].filter(Boolean).join(": ")}</span></td><td className="font-mono">{g.clients}</td><td className="font-mono">{g.devices}</td>
          <td className="font-mono text-[13px]">{g.authorized_networks.join(", ") || <span className="font-sans text-stale">None, so no device is contacted</span>}{!!g.requested_networks.length && <span className="block font-sans text-stale">Waiting for approval: <span className="font-mono">{g.requested_networks.join(", ")}</span></span>}</td>
          {can && <td className="text-right whitespace-nowrap"><Button kind="quiet" onClick={() => setEdit({ ...g, authorized_networks: [...g.authorized_networks, ...g.requested_networks] })}>Edit</Button><Button kind="quiet" onClick={() => setDel(g)}>Delete</Button></td>}</tr>)}</tbody></table></Scroll>}
      {edit && <RecordForm title={edit.id ? "Edit network" : "Add network"} initial={edit} onClose={() => setEdit(null)} onDone={(r) => !edit.id && setGroup((r as Row).id)}
        submit={(b) => (edit.id ? api(`/groups/${edit.id}`, { method: "PUT", body: b }) : api("/groups", { body: b }))}
        fields={[{ key: "name", label: "Name", required: true }, { key: "description", label: "Description", type: "area" }, { key: "authorized_networks", label: mine ? "Management addresses of your devices" : "Authorized networks", type: "lines", mono: true, hint: mine ? "One per line, such as 10.10.0.0/24. The administrator approves them before the server contacts any device." : "One per line, such as 10.10.0.0/24. The server only contacts devices inside these networks." }, ...(mine ? [] : [{ key: "telnet_networks", label: "Isolated networks where Telnet is tolerated", type: "lines" as const, mono: true, hint: "Leave empty unless an old device supports nothing else. Private networks only, at most /20. Each device needs its own approval too." }]), custom]} />}
      {del && <Confirm title={`Delete ${del.name}?`} text="Only an empty network can be deleted. Its monitoring history is deleted with it." action="Delete network" onClose={() => setDel(null)} onYes={async () => { await api(`/groups/${del.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["groups"] }); }} />}
    </Page>
  );
}

export function Users() {
  const q = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users") }), { groups } = useApp();
  const [edit, setEdit] = useState<Partial<User> | null>(null), [reset, setReset] = useState<User | null>(null), me = useApp().user;
  return (
    <Page title="Staff users" intro="People who run this server. Client sign-ins are managed under Client accounts." actions={<Button kind="main" onClick={() => setEdit({ role: "engineer", is_active: true })}>Add user</Button>}>
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : <Scroll><table className="tbl"><thead><tr><th>User</th><th>Role</th><th>Networks</th><th>Last sign-in</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>
        {q.data?.map((u) => <tr key={u.id}><td className="font-semibold">{u.username}<span className="block text-[13px] font-normal text-muted">{u.full_name}{!u.is_active && " (disabled)"}{u.two_factor && <span className="block">Two-factor on</span>}</span></td><td>{u.role}</td><td>{u.role === "admin" ? "All" : u.group_ids.map((g) => groups.find((x) => x.id === g)?.name).join(", ") || "None"}</td><td>{when(u.last_login_at)}</td><td className="text-right whitespace-nowrap">{u.two_factor && u.id !== me.id && <Button kind="quiet" onClick={() => setReset(u)}>Reset two-factor</Button>}<Button kind="quiet" onClick={() => setEdit(u)}>Edit</Button></td></tr>)}</tbody></table></Scroll>}
      {reset && <RecordForm title={`Turn two-factor sign-in of ${reset.username} off?`} action="Turn off" initial={{}} onClose={() => setReset(null)} submit={(b) => api(`/users/${reset.id}/two-factor/reset`, { body: b })} fields={[{ key: "password", label: "Your password", type: "password", required: true, hint: "Only if the person lost the phone. Make sure that it is really this person who asks. All sessions end." }]} />}
      {edit && <RecordForm title={edit.id ? "Edit user" : "Add user"} initial={edit} onClose={() => setEdit(null)} submit={(b) => (edit.id ? api(`/users/${edit.id}`, { method: "PUT", body: b }) : api("/users", { body: b }))}
        fields={[{ key: "username", label: "Username", required: true }, { key: "full_name", label: "Full name" }, { key: "role", label: "Role", type: "select", options: [["viewer", "Viewer: read only"], ["operator", "Operator: read and acknowledge alerts"], ["engineer", "Engineer: read and edit"], ["admin", "Administrator: everything"]] },
          { key: "group_ids", label: "Networks", type: "multi", options: groups.map((g) => [g.id, g.tenant ? `${g.tenant}: ${g.name}` : g.name]), show: (v) => v.role !== "admin" }, { key: "is_active", label: "Can sign in", type: "check" },
          { key: "password", label: edit.id ? "New temporary password" : "Temporary password", type: "password", nullable: true, required: !edit.id, hint: edit.id ? "Leave empty to keep the current one." : "At least 12 characters. The user must change it at first sign-in." }]} />}
    </Page>
  );
}

export function Locations() {
  const q = useGroupQuery("/locations"), clients = useGroupQuery("/clients"), devices = useGroupQuery("/devices"), gid = useApp().group!.id, can = useCanEdit(), qc = useQueryClient();
  const [edit, setEdit] = useState<Partial<Row> | null>(null), [del, setDel] = useState<Row | null>(null);
  const n = (r: Row[] | undefined, id: number) => r?.filter((x) => x.location_id === id).length ?? 0;
  return (
    <Page title="Locations" actions={can && <Button kind="main" onClick={() => setEdit({})}>Add location</Button>}>
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No locations yet. Locations named in voice or Excel records are added automatically.</Empty> : <Scroll><table className="tbl"><thead><tr><th>Location</th><th>Customers</th><th>Devices</th>{can && <th><span className="sr-only">Actions</span></th>}</tr></thead><tbody>
        {q.data.map((l) => <tr key={l.id}><td className="font-semibold">{l.name}<span className="block text-[13px] font-normal text-muted">{l.address}</span></td><td className="font-mono">{n(clients.data, l.id)}</td><td className="font-mono">{n(devices.data, l.id)}</td>{can && <td className="text-right whitespace-nowrap"><Button kind="quiet" onClick={() => setEdit(l)}>Edit</Button><Button kind="quiet" onClick={() => setDel(l)}>Delete</Button></td>}</tr>)}</tbody></table></Scroll>}
      {edit && <RecordForm title={edit.id ? "Edit location" : "Add location"} initial={edit} onClose={() => setEdit(null)} submit={saveRecord("/locations", gid, edit.id)} fields={[{ key: "name", label: "Name", required: true }, { key: "address", label: "Address or notes", type: "area" }, custom]} />}
      {del && <Confirm title={`Delete ${del.name}?`} text="Clients and devices at this location stay, without a location." action="Delete location" onClose={() => setDel(null)} onYes={async () => { await api(`/locations/${del.id}`, { method: "DELETE" }); qc.invalidateQueries(); }} />}
    </Page>
  );
}

export function Organizations() {
  const q = useGroupQuery("/organizations"), clients = useGroupQuery("/clients"), gid = useApp().group!.id, can = useCanEdit(), qc = useQueryClient();
  const [edit, setEdit] = useState<Partial<Row> | null>(null), [del, setDel] = useState<Row | null>(null);
  return (
    <Page title="Organizations" intro="A company that owns one or more customers in this network." actions={can && <Button kind="main" onClick={() => setEdit({})}>Add organization</Button>}>
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No organizations yet. They are optional: use them when one company has several connections.</Empty> : <Scroll><table className="tbl"><thead><tr><th>Organization</th><th>Contact</th><th>Customers</th>{can && <th><span className="sr-only">Actions</span></th>}</tr></thead><tbody>
        {q.data.map((o) => <tr key={o.id}><td className="font-semibold">{o.name}<span className="block text-[13px] font-normal text-muted">{o.notes}</span></td><td>{o.contact}</td><td>{clients.data?.filter((c) => c.organization_id === o.id).map((c, i) => <span key={c.id}>{i > 0 && ", "}<Link className="hover:underline" to={`/clients/${c.id}`}>{c.name}</Link></span>)}</td>
          {can && <td className="text-right whitespace-nowrap"><Button kind="quiet" onClick={() => setEdit(o)}>Edit</Button><Button kind="quiet" onClick={() => setDel(o)}>Delete</Button></td>}</tr>)}</tbody></table></Scroll>}
      {edit && <RecordForm title={edit.id ? "Edit organization" : "Add organization"} initial={edit} onClose={() => setEdit(null)} submit={saveRecord("/organizations", gid, edit.id)} fields={[{ key: "name", label: "Name", required: true }, { key: "contact", label: "Contact", hint: "Person, phone or e-mail" }, { key: "notes", label: "Notes", type: "area" }, custom]} />}
      {del && <Confirm title={`Delete ${del.name}?`} text="Its customers stay, without an organization." action="Delete organization" onClose={() => setDel(null)} onYes={async () => { await api(`/organizations/${del.id}`, { method: "DELETE" }); qc.invalidateQueries(); }} />}
    </Page>
  );
}

export function History() {
  const q = useGroupQuery("/audit?limit=200");
  return (
    <Page title="Change history" intro="Every change, import and AI lookup in this network. Entries cannot be edited or deleted.">
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>Nothing has happened in this network yet.</Empty> : <Scroll><table className="tbl"><thead><tr><th>When</th><th>Who</th><th>What</th><th>Details</th></tr></thead><tbody>
        {q.data.map((a) => <tr key={a.id}><td className="whitespace-nowrap">{when(a.created_at)}</td><td>{a.username}</td><td>{a.action.replaceAll("_", " ")} {a.object_type.replaceAll("_", " ")}</td>
          <td><details><summary className="text-muted">Show</summary><pre className="max-w-[60ch] overflow-x-auto font-mono text-[12px] whitespace-pre-wrap">{JSON.stringify(a.detail, null, 1)}</pre></details></td></tr>)}</tbody></table></Scroll>}
    </Page>
  );
}
