import { useState } from "react";
import type { Topology } from "../api";
import { useGroupQuery } from "../ctx";
import { TopologyView } from "../Topology";
import { Empty, ErrorNote, Loading, Note, Page } from "../ui";

export function TopologyPage() {
  const locs = useGroupQuery("/locations"), [loc, setLoc] = useState(""), [q, setQ] = useState(""), [show, setShow] = useState<"both" | "primary" | "backup">("both");
  const t = useGroupQuery<Topology>(`/topology${loc ? `?location_id=${loc}` : ""}`, { refetch: 60_000 });
  return (
    <Page title="Topology" intro="Drawn only from recorded paths and from neighbours that devices report.">
      <div className="flex flex-wrap gap-3">
        <input className="input max-w-xs" type="search" aria-label="Find a device" placeholder="Find a device" value={q} onChange={(e) => setQ(e.target.value)} />
        <select className="input max-w-52" aria-label="Location" value={loc} onChange={(e) => setLoc(e.target.value)}><option value="">All locations</option>{locs.data?.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</select>
        <select className="input max-w-52" aria-label="Paths" value={show} onChange={(e) => setShow(e.target.value as typeof show)}><option value="both">All links</option><option value="primary">Used by primary paths</option><option value="backup">Used by backup paths</option></select>
      </div>
      <ErrorNote error={t.error} />
      {t.isPending ? <Loading /> : !t.data?.nodes.length ? <Empty>There are no devices to draw yet.</Empty> : t.data && <TopologyView data={t.data} search={q} show={show} height={600} />}
      {!!t.data?.unknown_segments && <Note tone="warn">{t.data.unknown_segments} path segments touch an unknown hop, so they are not drawn here. Open the client to see where the gap is.</Note>}
    </Page>
  );
}
