import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, ApiError, type Draft, type Hop, type Issue, type Kind, type PathDraft } from "./api";
import { useApp, useGroupQuery } from "./ctx";
import { CustomFields } from "./RecordForm";
import { Button, ErrorNote, Field, IssueList, Note, PathTag } from "./ui";

function PathForm({ kind, value, onChange, issues, onNew }: { kind: Kind; value: PathDraft; onChange: (p: PathDraft) => void; issues: Issue[]; onNew: (name: string) => void }) {
  const set = (p: Partial<PathDraft>) => onChange({ ...value, ...p });
  const hop = (i: number, h: Partial<Hop>) => set({ hops: value.hops.map((x, n) => (n === i ? { ...x, ...h } : x)) });
  const move = (i: number, by: number) => { const h = [...value.hops]; [h[i], h[i + by]] = [h[i + by], h[i]]; set({ hops: h }); };
  return (
    <fieldset className="panel min-w-0 p-4">
      <legend className="px-1"><PathTag kind={kind} /></legend>
      <ol className="flex flex-col gap-3">
        {value.hops.map((h, i) => {
          const question = issues.find((x) => x.level === "question" && x.field === `${kind}.hops.${i}`);
          return (
            <li key={i} className="flex flex-col gap-2 border-b border-line pb-3">
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-[1.3fr_1fr_1fr]">
                <input className="input col-span-2 sm:col-span-1" list="device-names" aria-label={`${kind} hop ${i + 1} device`} placeholder="Device name, or ? if unknown" value={h.device} onChange={(e) => hop(i, { device: e.target.value })} />
                <input className="input font-mono" aria-label={`${kind} hop ${i + 1} port in`} placeholder="Port in" value={h.ingress} onChange={(e) => hop(i, { ingress: e.target.value })} />
                <input className="input font-mono" aria-label={`${kind} hop ${i + 1} port out`} placeholder="Port out" value={h.egress} onChange={(e) => hop(i, { egress: e.target.value })} />
              </div>
              {question && (
                <Note tone="warn"><div className="flex flex-wrap items-center gap-2"><span>{question.message}</span>
                  {question.options.map((o) => <Button key={o} onClick={() => hop(i, { device: o })}>{o}</Button>)}
                  <Button onClick={() => onNew(h.device)}>It is a new device</Button></div></Note>
              )}
              <div className="flex gap-1">
                <Button kind="quiet" disabled={i === 0} onClick={() => move(i, -1)}>Move up</Button>
                <Button kind="quiet" disabled={i === value.hops.length - 1} onClick={() => move(i, 1)}>Move down</Button>
                <Button kind="quiet" onClick={() => set({ hops: value.hops.filter((_, n) => n !== i) })}>Remove</Button>
              </div>
            </li>
          );
        })}
      </ol>
      <Button className="my-3" onClick={() => set({ hops: [...value.hops, { device: "", ingress: "", egress: "" }] })}>Add device</Button>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="VLAN">{(id) => <input id={id} className="input font-mono" inputMode="numeric" value={value.vlan ?? ""} onChange={(e) => set({ vlan: e.target.value ? Number(e.target.value.replace(/\D/g, "")) || null : null })} />}</Field>
        <Field label="LAN">{(id) => <input id={id} className="input font-mono" placeholder="10.20.0.0/24" value={value.lan} onChange={(e) => set({ lan: e.target.value })} />}</Field>
        <Field label="LAN test address" hint="The router pings this to test the client LAN.">{(id) => <input id={id} className="input font-mono" value={value.probe_ip} onChange={(e) => set({ probe_ip: e.target.value })} />}</Field>
        <Field label="Next hop">{(id) => <input id={id} className="input font-mono" value={value.next_hop} onChange={(e) => set({ next_hop: e.target.value })} />}</Field>
      </div>
    </fieldset>
  );
}

/** Review form used by manual entry and by voice. Nothing is stored until the user presses save. */
export function DraftEditor({ initial, initialIssues, voiceSession, onSaved }: { initial: Draft; initialIssues?: Issue[]; voiceSession?: number; onSaved: (clientId: number) => void }) {
  const [draft, setDraft] = useState<Draft>(initial);
  const [issues, setIssues] = useState<Issue[] | undefined>(initialIssues);
  const gid = useApp().group!.id, qc = useQueryClient();
  const devices = useGroupQuery("/devices"), locations = useGroupQuery("/locations"), clients = useGroupQuery("/clients"), orgs = useGroupQuery("/organizations");
  const change = (d: Partial<Draft>) => setDraft((x) => ({ ...x, ...d }));

  const check = useMutation({
    mutationFn: (d: Draft) => api<{ draft: Draft; issues: Issue[]; complete: boolean }>(`/transmissions/validate?group_id=${gid}`, { body: d }),
    onSuccess: (r) => { setDraft(r.draft); setIssues(r.issues); },
  });
  const save = useMutation({
    mutationFn: (incomplete: boolean) => api<{ client_id: number }>(`/transmissions?group_id=${gid}&allow_incomplete=${incomplete}${voiceSession ? `&voice_session_id=${voiceSession}` : ""}`, { body: draft }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["g", gid] }); onSaved(r.client_id); },
    onError: (e) => { if (e instanceof ApiError && e.issues.length) setIssues(e.issues); },
  });
  const incomplete = save.error instanceof ApiError && save.error.status === 409;
  const asNew = (name: string) => { const d = { ...draft, new_devices: [...draft.new_devices, name] }; setDraft(d); check.mutate(d); };

  return (
    <div className="flex flex-col gap-4">
      <datalist id="device-names">{devices.data?.map((d) => <option key={d.id} value={d.name} />)}</datalist>
      <datalist id="location-names">{locations.data?.map((d) => <option key={d.id} value={d.name} />)}</datalist>
      <datalist id="organization-names">{orgs.data?.map((d) => <option key={d.id} value={d.name} />)}</datalist>
      <datalist id="client-names">{clients.data?.map((d) => <option key={d.id} value={d.name} />)}</datalist>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Field label="Customer or branch">{(id) => <input id={id} className="input" list="client-names" value={draft.client} onChange={(e) => change({ client: e.target.value })} />}</Field>
        <Field label="Transmission name">{(id) => <input id={id} className="input" value={draft.name} onChange={(e) => change({ name: e.target.value })} />}</Field>
        <Field label="Organization">{(id) => <input id={id} className="input" list="organization-names" value={draft.organization} onChange={(e) => change({ organization: e.target.value })} />}</Field>
        <Field label="Client identifier">{(id) => <input id={id} className="input" value={draft.client_code} onChange={(e) => change({ client_code: e.target.value })} />}</Field>
        <Field label="Location">{(id) => <input id={id} className="input" list="location-names" value={draft.location} onChange={(e) => change({ location: e.target.value })} />}</Field>
      </div>
      <p className="text-muted">List devices in the order traffic passes them, from the router towards the client.</p>
      <div className="grid gap-4 lg:grid-cols-2">
        {(["primary", "backup"] as const).map((k) => <PathForm key={k} kind={k} value={draft[k]} issues={issues ?? []} onChange={(p) => change({ [k]: p })} onNew={asNew} />)}
      </div>
      <Field label="Notes">{(id) => <textarea id={id} className="input" rows={2} value={draft.notes} onChange={(e) => change({ notes: e.target.value })} />}</Field>
      <CustomFields value={draft.custom} onChange={(custom) => change({ custom })} />
      {issues && <IssueList issues={issues} />}
      <ErrorNote error={check.error} />
      {!incomplete && save.error && <Note tone="error">{save.error.message}</Note>}
      {incomplete && (
        <Note tone="warn"><div className="flex flex-wrap items-center gap-3"><span>Some information is missing. You can save it as incomplete and unverified, and finish it later.</span>
          <Button disabled={save.isPending} onClick={() => save.mutate(true)}>Save as incomplete</Button></div></Note>
      )}
      <div className="flex justify-end gap-2">
        <Button disabled={check.isPending} onClick={() => check.mutate(draft)}>Check</Button>
        <Button kind="main" disabled={save.isPending} onClick={() => save.mutate(false)}>Save transmission</Button>
      </div>
    </div>
  );
}
