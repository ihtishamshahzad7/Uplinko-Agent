import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, when, type Row } from "../api";
import { useCanAck, useGroupQuery } from "../ctx";
import { RecordForm } from "../RecordForm";
import { Button, Empty, ErrorNote, Loading, Page, Severity } from "../ui";

export function Alerts() {
  const [view, setView] = useState<"open" | "recovered">("open"), [ack, setAck] = useState<Row | null>(null), can = useCanAck(), qc = useQueryClient();
  const q = useGroupQuery<Row[]>(`/alerts?state=${view}`, { refetch: 15_000 });
  const quick = useMutation({ mutationFn: (id: number) => api(`/alerts/${id}/acknowledge`, { body: { note: "" } }), onSuccess: () => qc.invalidateQueries() });
  return (
    <Page title="Alerts" intro="One entry per problem, from detection to recovery. An alert closes by itself when evidence shows that the problem is gone.">
      <div role="group" aria-label="Alerts shown" className="flex gap-2">{([["open", "Open"], ["recovered", "Recovered"]] as const).map(([k, t]) => <Button key={k} aria-pressed={view === k} className={view === k ? "!border-ink !bg-sunken" : ""} onClick={() => setView(k)}>{t}</Button>)}</div>
      <ErrorNote error={q.error ?? quick.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>{view === "open" ? "No open alerts." : "No alert has recovered yet."}</Empty> : (
        <ul className="flex flex-col gap-3">
          {q.data.map((a) => (
            <li key={a.id} className={`panel p-4 ${a.acknowledged_at || a.recovered_at ? "" : "border-down"}`}>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0"><h2 className="flex flex-wrap items-center gap-2"><Severity value={a.severity} />{a.event}: {a.client_id ? <Link className="hover:underline" to={`/clients/${a.client_id}${a.transmission_id ? `?t=${a.transmission_id}` : ""}`}>{a.target_name}</Link> : a.device_id ? <Link className="hover:underline" to={`/devices/${a.device_id}`}>{a.target_name}</Link> : a.target_name}</h2>
                  <p className="mt-1">{a.summary}</p></div>
                {can && view === "open" && !a.acknowledged_at && <div className="flex gap-2"><Button disabled={quick.isPending} onClick={() => quick.mutate(a.id)}>Acknowledge</Button><Button kind="quiet" onClick={() => setAck(a)}>With a note</Button></div>}
              </div>
              <dl className="mt-3 flex flex-wrap gap-x-8 gap-y-1 text-[13px]">
                {([["Detected", when(a.detected_at)], ["Last healthy", a.last_healthy_at ? when(a.last_healthy_at) : "not seen healthy yet"], a.recovered_at ? ["Recovered", when(a.recovered_at)] : ["Last confirmed", `${when(a.last_seen_at)}, ${a.checks_seen} checks`], ["Location", a.location], ["Affects", a.affected.length > 6 ? `${a.affected.slice(0, 6).join(", ")} and ${a.affected.length - 6} more` : a.affected.join(", ")], ["Acknowledged", a.acknowledged_at && `${a.acknowledged_by}, ${when(a.acknowledged_at)}`], ["Note", a.note]] as [string, string][])
                  .filter(([, v]) => v).map(([k, v]) => <div key={k}><dt className="text-muted">{k}</dt><dd>{v}</dd></div>)}
              </dl>
              <details className="mt-2 text-[13px]"><summary className="text-muted">Evidence</summary><ul className="mt-1 list-disc pl-5">{String(a.evidence).split("; ").map((e, i) => <li key={i}>{e}</li>)}{a.recovery_evidence && <li className="text-live">Recovery: {a.recovery_evidence}</li>}</ul></details>
            </li>))}
        </ul>)}
      {ack && <RecordForm title="Acknowledge alert" initial={{}} action="Acknowledge" onClose={() => setAck(null)} submit={(b) => api(`/alerts/${ack.id}/acknowledge`, { body: b })} fields={[{ key: "note", label: "Note", type: "area", hint: "For example who is working on it." }]} />}
    </Page>
  );
}
