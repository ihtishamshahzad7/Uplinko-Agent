import { useState } from "react";
import { Link } from "react-router-dom";
import { when, type Kind, type Tx } from "../api";
import { useGroupQuery } from "../ctx";
import { Empty, ErrorNote, Loading, Page, Scroll, Severity, State } from "../ui";

const RANK = { critical: 0, major: 1, minor: 2, none: 3 };

export function Failover() {
  const q = useGroupQuery<Tx[]>("/transmissions", { refetch: 20_000 }), [only, setOnly] = useState("");
  const heads = [...new Set(q.data?.map((t) => t.assessment.headline))].sort();
  const rows = q.data?.filter((t) => !only || t.assessment.headline === only).sort((a, b) => RANK[a.assessment.severity] - RANK[b.assessment.severity]);
  const cell = (t: Tx, k: Kind) => {
    const p = t.paths[k];
    if (!p) return <span className="text-muted">Not recorded</span>;
    return <><State value={p.status} /><span className="block text-[13px]">{p.devices.join(" → ")}{p.vlan ? `, VLAN ${p.vlan}` : ""}</span>
      {p.failed_at && <span className="block text-[13px] text-down">At {p.failed_at}</span>}<span className="block text-[13px] text-muted">Checked {when(p.checked_at)}{p.status !== "HEALTHY" && p.last_healthy_at ? `, healthy until ${when(p.last_healthy_at)}` : ""}</span></>;
  };
  return (
    <Page title="Primary and backup" intro="Each backup is judged as a complete path, not by whether its router is online. Uplinko Agent never switches traffic itself.">
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No transmissions are recorded in this group yet.</Empty> : (
        <>
          <select className="input max-w-sm" aria-label="Result" value={only} onChange={(e) => setOnly(e.target.value)}><option value="">All results</option>{heads.map((h) => <option key={h}>{h}</option>)}</select>
          <Scroll><table className="tbl"><thead><tr><th>Client</th><th>Primary</th><th>Backup</th><th>Result and next step</th></tr></thead><tbody>
            {rows?.map((t) => <tr key={t.id}><td><Link className="font-semibold hover:underline" to={`/clients/${t.client_id}?t=${t.id}`}>{t.client}</Link>{t.name !== "Main" && <span className="block text-[13px] text-muted">{t.name}</span>}</td>
              <td>{cell(t, "primary")}</td><td>{cell(t, "backup")}</td><td className="min-w-72"><span className="flex flex-wrap items-center gap-2 font-medium">{t.assessment.headline}{t.assessment.severity !== "none" && <Severity value={t.assessment.severity} />}</span><span className="text-[13px]">{t.assessment.action}</span></td></tr>)}
          </tbody></table></Scroll>
        </>
      )}
    </Page>
  );
}
