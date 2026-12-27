import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, emptyDraft, when, type Draft, type Kind, type PathInfo, type Row, type Topology, type Tx } from "../api";
import { AssessmentBox } from "../Assessment";
import { useCanEdit, useGroupQuery } from "../ctx";
import { CustomList } from "../RecordForm";
import { DraftEditor } from "../DraftEditor";
import { TopologyView } from "../Topology";
import { Button, Confirm, Empty, ErrorNote, Loading, Modal, Note, Page, PathTag, Scroll, State } from "../ui";

export function Clients() {
  const clients = useGroupQuery("/clients"), txs = useGroupQuery<Tx[]>("/transmissions", { refetch: 30_000 }), locs = useGroupQuery("/locations"), orgs = useGroupQuery("/organizations");
  const [q, setQ] = useState(""), [loc, setLoc] = useState(""), [adding, setAdding] = useState(false);
  const nav = useNavigate(), edit = useCanEdit();
  const rows = clients.data?.filter((c) => (!loc || String(c.location_id) === loc) && `${c.name} ${c.client_code}`.toLowerCase().includes(q.toLowerCase()));
  const cell = (t: Tx | undefined, k: Kind) => {
    const p = t?.paths[k];
    return p ? <><State value={p.status} /><span className="block text-[13px] text-muted">{p.devices.join(" → ")}{p.vlan ? `, VLAN ${p.vlan}` : ""}</span></> : <span className="text-muted">Not recorded</span>;
  };
  return (
    <Page title="Customers and branches" actions={edit && <Button kind="main" onClick={() => setAdding(true)}>Add transmission</Button>}>
      <ErrorNote error={clients.error ?? txs.error} />
      {clients.isPending ? <Loading /> : !clients.data?.length ? (
        <Empty action={edit && <div className="flex flex-wrap gap-2"><Button onClick={() => nav("/voice")}>Teach by voice</Button><Button onClick={() => nav("/import")}>Import from Excel</Button></div>}>No customers or branches yet. Each one gets a primary and a backup transmission. Describe one by voice, import many from Excel, or add one by hand.</Empty>
      ) : (
        <>
          <div className="flex flex-wrap gap-3">
            <input className="input max-w-xs" type="search" aria-label="Search customers" placeholder="Search by name or identifier" value={q} onChange={(e) => setQ(e.target.value)} />
            <select className="input max-w-52" aria-label="Location" value={loc} onChange={(e) => setLoc(e.target.value)}><option value="">All locations</option>{locs.data?.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</select>
          </div>
          <Scroll><table className="tbl"><thead><tr><th>Customer or branch</th><th>Primary</th><th>Backup</th><th>Record</th></tr></thead><tbody>
            {rows?.flatMap((c) => { const mine = txs.data?.filter((t) => t.client_id === c.id) ?? []; return (mine.length ? mine : [undefined]).map((t) => (
              <tr key={`${c.id}-${t?.id}`}><td><Link className="font-semibold hover:underline" to={`/clients/${c.id}${t ? `?t=${t.id}` : ""}`}>{c.name}{t && t.name !== "Main" && ` (${t.name})`}</Link><span className="block text-[13px] text-muted">{[orgs.data?.find((o) => o.id === c.organization_id)?.name, c.client_code, locs.data?.find((l) => l.id === c.location_id)?.name].filter(Boolean).join(", ")}</span></td>
                <td>{cell(t, "primary")}</td><td>{cell(t, "backup")}</td><td>{t ? <State value={t.verification_state} /> : ""}</td></tr>)); })}
            {!rows?.length && <tr><td colSpan={4} className="text-muted">No customer matches this search.</td></tr>}
          </tbody></table></Scroll>
        </>
      )}
      {adding && <Modal wide title="Add transmission" onClose={() => setAdding(false)}><DraftEditor initial={emptyDraft()} onSaved={(id) => nav(`/clients/${id}`)} /></Modal>}
    </Page>
  );
}

function PathPanel({ p }: { p: PathInfo }) {
  return (
    <section className="panel min-w-0 p-4">
      <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-1"><PathTag kind={p.kind} /><State value={p.status} /><State value={p.verification} />{!p.complete && <span className="text-stale">Incomplete</span>}</div>
      <ol className="font-mono text-[13px]">
        {p.hops.map((h, i) => <li key={i} className="flex flex-wrap gap-x-2 py-0.5"><span className="text-muted">{i + 1}</span><span className={h.unknown ? "text-unknown" : "font-medium"}>{h.unknown ? "Unknown hop" : h.device}</span><span className="text-muted">{[h.ingress && `in ${h.ingress}`, h.egress && `out ${h.egress}`].filter(Boolean).join(", ")}</span></li>)}
      </ol>
      <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5"><dt className="text-muted">VLAN</dt><dd className="font-mono">{p.vlan ?? "missing"}</dd><dt className="text-muted">LAN</dt><dd className="font-mono">{p.lan || "missing"}</dd>{p.next_hop && <><dt className="text-muted">Next hop</dt><dd className="font-mono">{p.next_hop}</dd></>}</dl>
      {p.failed_at && <p className="mt-3 font-medium text-down">Problem at {p.failed_at}</p>}
      <h3 className="mt-4 font-semibold">Why this status <span className="font-normal text-muted">{p.confidence} confidence, checked {when(p.checked_at)}{p.status !== "HEALTHY" && p.last_healthy_at && `, healthy until ${when(p.last_healthy_at)}`}</span></h3>
      <ul className="mt-1 list-disc pl-5">{p.status_evidence.map((e) => <li key={e}>{e}</li>)}</ul>
      <details className="mt-3"><summary className="font-semibold">What devices confirm <span className="font-normal text-muted">verified {when(p.last_verified_at)}</span></summary>
        <ul className="mt-1 flex flex-col gap-0.5">{p.verification_evidence.map((e) => <li key={e.text} className="flex gap-2"><span className={`w-20 shrink-0 ${e.ok ? "text-live" : e.ok === false ? "text-down" : "text-muted"}`}>{e.ok ? "Confirmed" : e.ok === false ? "Problem" : "No data"}</span>{e.text}</li>)}</ul></details>
      {p.source_ref && <p className="mt-3 text-[13px] text-muted">Source: {p.source_ref}</p>}
    </section>
  );
}

type Item = { transmission: Tx; topology: Topology; draft: Draft };

function TxHistory({ id }: { id: number }) {
  const q = useQuery({ queryKey: ["tx-history", id], queryFn: () => api<{ periods: Row[]; failovers: Row[] }>(`/transmissions/${id}/history`), refetchInterval: 30_000 });
  if (!q.data) return <ErrorNote error={q.error} />;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <section className="min-w-0"><h2 className="mb-2">Failover checks</h2>{q.data.failovers.length ? <ul className="panel divide-y divide-line">{q.data.failovers.slice(0, 10).map((f) => <li key={f.id} className="px-4 py-3"><p className="font-medium">{f.headline} <span className="font-normal text-muted">{when(f.created_at)}</span></p><p className="text-[13px]">{f.action}</p>
        <details className="text-[13px]"><summary className="text-muted">Backup evidence{f.backup_checked_live && ", read again at that moment"}</summary><ul className="list-disc pl-5">{f.backup_evidence.map((e: string) => <li key={e}>{e}</li>)}</ul></details></li>)}</ul> : <p className="text-muted">The primary path has not failed since monitoring started.</p>}</section>
      <section className="min-w-0"><h2 className="mb-2">Status over time</h2>{q.data.periods.length ? <Scroll><table className="tbl"><tbody>{q.data.periods.slice(0, 20).map((p) => <tr key={p.id}><td><PathTag kind={p.kind} /></td><td><State value={p.state} /></td><td className="whitespace-nowrap">{when(p.started_at)} to {p.ended_at ? when(p.ended_at) : "now"}</td></tr>)}</tbody></table></Scroll> : <p className="text-muted">No checks yet.</p>}</section>
    </div>
  );
}

export function ClientDetail() {
  const id = Number(useParams().id), [params, setParams] = useSearchParams(), qc = useQueryClient(), nav = useNavigate(), edit = useCanEdit();
  const q = useQuery({ queryKey: ["client", id], refetchInterval: 20_000, queryFn: () => api<{ client: Row; transmissions: Item[] }>(`/clients/${id}/transmission`) });
  const [show, setShow] = useState<"both" | Kind>("both"), [mode, setMode] = useState<"" | "edit" | "add" | "delete" | "remove">(""), [saved, setSaved] = useState("");
  if (q.isPending) return <Loading />;
  if (q.error || !q.data) return <Page title="Client"><ErrorNote error={q.error} /></Page>;
  const { client, transmissions } = q.data, item = transmissions.find((x) => String(x.transmission.id) === params.get("t")) ?? transmissions[0];
  const t = item?.transmission, topology = item?.topology;
  const refresh = () => { setMode(""); qc.invalidateQueries(); };
  const snapshot = async () => { try { await api(`/topology/snapshots?group_id=${client.group_id}&transmission_id=${t.id}`, { body: { label: "" } }); setSaved("Snapshot saved"); } catch (e) { setSaved((e as Error).message); } };
  const blank = { ...emptyDraft(), client: client.name, client_code: client.client_code, location: client.location, organization: client.organization };
  return (
    <Page title={client.name} intro={[client.organization, client.client_code, client.location].filter(Boolean).join(", ")}
      actions={edit && <><Button kind="danger" onClick={() => setMode("delete")}>Delete customer</Button>{t && <><Button onClick={snapshot}>Save snapshot</Button><Button onClick={() => setMode("add")}>Add another transmission</Button></>}<Button kind="main" onClick={() => setMode(t ? "edit" : "add")}>{t ? "Edit transmission" : "Add transmission"}</Button></>}>
      {saved && <Note>{saved}</Note>}
      {transmissions.length > 1 && <div role="group" aria-label="Transmissions" className="flex flex-wrap gap-2">{transmissions.map((x) => <Button key={x.transmission.id} aria-pressed={x === item} className={x === item ? "!border-ink !bg-sunken" : ""} onClick={() => setParams({ t: String(x.transmission.id) })}>{x.transmission.name}</Button>)}</div>}
      {!t || !topology ? <Empty>No transmission is recorded for this customer.</Empty> : (
        <>
          <AssessmentBox a={t.assessment} />
          <div role="group" aria-label="Paths shown" className="flex gap-2">{(["both", "primary", "backup"] as const).map((k) => <Button key={k} aria-pressed={show === k} className={show === k ? "!bg-sunken !border-ink" : ""} onClick={() => setShow(k)}>{k === "both" ? "Both paths" : <PathTag kind={k} />}</Button>)}</div>
          <TopologyView data={topology} show={show} height={460} />
          {topology.missing?.map((k) => <Note key={k} tone="warn">No {k} path is recorded for this customer.</Note>)}
          <div className="grid gap-4 lg:grid-cols-2">{topology.paths!.map((p) => <PathPanel key={p.id} p={p} />)}</div>
          <CustomList value={t.custom} />
          <TxHistory id={t.id} />
          <p className="text-[13px] text-muted">Last changed {when(t.updated_at)}. {t.notes} {edit && transmissions.length > 1 && <button className="underline" onClick={() => setMode("remove")}>Delete this transmission</button>}</p>
        </>
      )}
      {(mode === "edit" || mode === "add") && <Modal wide title={mode === "edit" ? "Edit transmission" : "Add transmission"} onClose={() => setMode("")}><DraftEditor initial={mode === "edit" ? { ...emptyDraft(), ...item.draft } : { ...blank, name: t ? "" : "Main" }} onSaved={refresh} /></Modal>}
      {mode === "remove" && <Confirm title={`Delete ${t.name}?`} text="This deletes the primary and backup path of this transmission. The client and devices stay." action="Delete transmission" onClose={() => setMode("")} onYes={async () => { await api(`/transmissions/${t.id}`, { method: "DELETE" }); qc.invalidateQueries(); }} />}
      {mode === "delete" && <Confirm title={`Delete ${client.name}?`} text="This deletes the client with all its primary and backup records. Devices stay in the inventory. The change history keeps a copy." action="Delete customer" onClose={() => setMode("")}
        onYes={async () => { for (const x of transmissions) await api(`/transmissions/${x.transmission.id}`, { method: "DELETE" }); await api(`/clients/${id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["g"] }); nav("/clients"); }} />}
    </Page>
  );
}
