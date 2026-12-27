import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { when, type PathInfo, type Topology } from "@web/api";
import { useGroupQuery } from "@web/ctx";
import { TopologyView } from "@web/Topology";
import { Empty, ErrorNote, Loading, Note, Page, PathTag, State } from "@web/ui";

export type Backup = { transmission_id: number; transmission: string; client: string; client_id: number; category: "verified" | "configured" | "suggested" | "none"; label: string; reason: string;
  source: { device: string | null; interface: string }; destination: { client: string; location: string; lan: string; device: string | null; interface: string };
  primary: PathInfo | null; backup: PathInfo | null; topology: Topology; shared_devices: string[]; failure_scope: string; missing: string[]; checks: string[];
  alternative: { steps: { device: string; device_id: number; status: string; link: { verification: string; evidence: string; vlans: number[] } | null }[]; open_points: string[]; unverified_links: number } | null;
  affected: { clients: { client: string; client_id: number; location: string; through: string[]; paths: string[] }[]; sites: string[]; services: string[] } };

export const CATEGORY: Record<Backup["category"], [string, string]> = {
  verified: ["Verified available backup", "text-live"], configured: ["Configured but unverified backup", "text-stale"],
  suggested: ["Suggested alternative requiring validation", "text-degraded"], none: ["No known backup path", "text-down"] };

function Tag({ value }: { value: Backup["category"] }) {
  const [text, color] = CATEGORY[value];
  return <span className={`inline-flex items-center gap-1.5 font-medium ${color}`}><svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.2">
    {value === "verified" ? <path d="M1 5.5 4 8.5 9 2" /> : value === "none" ? <path d="M1.5 1.5l7 7m0-7-7 7" /> : <circle cx="5" cy="5" r="3.7" strokeWidth="1.8" strokeDasharray={value === "suggested" ? "2.5 2" : undefined} />}</svg>{text}</span>;
}

function Chain({ p }: { p: PathInfo }) {
  return <ol className="flex flex-col gap-1">{p.hops.map((h, i) => <li key={i} className="flex flex-wrap items-baseline gap-x-2"><span className="w-5 font-mono text-[13px] text-muted">{i + 1}</span><span className={h.unknown ? "text-stale" : "font-medium"}>{h.unknown ? "Unknown device" : h.device}</span><span className="font-mono text-[13px] text-muted">{[h.ingress && `in ${h.ingress}`, h.egress && `out ${h.egress}`].filter(Boolean).join(", ")}</span></li>)}</ol>;
}

function PathCard({ kind, p }: { kind: "primary" | "backup"; p: PathInfo | null }) {
  return (
    <section className="panel flex flex-col gap-3 p-4"><h2 className="flex flex-wrap items-center gap-3"><PathTag kind={kind} />{p && <State value={p.status} />}</h2>
      {!p ? <p className="text-muted">Not recorded</p> : <>
        <Chain p={p} />
        <p className="text-[13px] text-muted">{[p.vlan && `VLAN ${p.vlan}`, p.lan && `LAN ${p.lan}`, `checked ${when(p.checked_at)}`, p.last_healthy_at && p.status !== "HEALTHY" && `last healthy ${when(p.last_healthy_at)}`].filter(Boolean).join(", ")}</p>
        {p.failed_at && <p className="text-down">The evidence points to {p.failed_at}</p>}
        <details className="text-[13px]"><summary className="text-muted">What is confirmed</summary><ul className="mt-1 flex flex-col gap-0.5">{p.verification_evidence.map((e, i) => <li key={i} className={e.ok === false ? "text-down" : e.ok ? "text-live" : "text-muted"}>{e.ok ? "Confirmed: " : e.ok === false ? "Problem: " : "Not confirmed: "}{e.text}</li>)}{p.status_evidence.map((e, i) => <li key={`s${i}`}>{e}</li>)}</ul></details></>}
    </section>
  );
}

function Detail({ b }: { b: Backup }) {
  const a = b.alternative, bad = b.failure_scope === "failed";
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <section className="panel flex flex-col gap-2 p-4">
        <h2><Link className="hover:underline" to={`/clients/${b.client_id}?t=${b.transmission_id}`}>{b.client}</Link>{b.transmission !== "Main" && ` (${b.transmission})`}</h2>
        <Tag value={b.category} /><p className="max-w-[80ch]">{b.reason}</p>
        <dl className="mt-1 flex flex-wrap gap-x-10 gap-y-2"><div><dt className="text-[13px] text-muted">From</dt><dd>{b.source.device ?? "not known"} <span className="font-mono text-[13px]">{b.source.interface}</span></dd></div>
          <div><dt className="text-[13px] text-muted">To</dt><dd>{[b.destination.client, b.destination.location].filter(Boolean).join(", ")} <span className="font-mono text-[13px]">{b.destination.lan}</span>{b.destination.device && <span className="block text-[13px] text-muted">through {b.destination.device} {b.destination.interface}</span>}</dd></div></dl>
      </section>
      <div className="grid gap-4 xl:grid-cols-2"><PathCard kind="primary" p={b.primary} /><PathCard kind="backup" p={b.backup} /></div>
      {a && <section className="panel flex flex-col gap-3 border-dashed p-4"><h2>Suggested way</h2>
        <Note tone="warn">This is only a suggestion from known links. It is not a working backup until someone has checked and configured it.</Note>
        <ol className="flex flex-col gap-1">{a.steps.map((s, i) => <li key={i} className="flex flex-wrap items-baseline gap-x-3"><span className="w-5 font-mono text-[13px] text-muted">{i + 1}</span><Link className="font-medium hover:underline" to={`/devices/${s.device_id}`}>{s.device}</Link><State value={s.status} />{s.link && <span className="text-[13px] text-muted">{s.link.verification === "VERIFIED" ? "link confirmed by the devices" : "link only recorded, not confirmed"}</span>}</li>)}</ol>
        {a.open_points.length > 0 && <ul className="list-disc pl-5 text-stale">{a.open_points.map((x, i) => <li key={i}>{x}</li>)}</ul>}</section>}
      <TopologyView data={b.topology} height={330} wheel />
      <div className="grid gap-4 xl:grid-cols-2">
        <section className="panel p-4"><h2>Recommended checks</h2><ul className="mt-2 list-disc pl-5">{b.checks.map((c, i) => <li key={i}>{c}</li>)}</ul></section>
        <section className="panel p-4"><h2>{bad ? "Also affected by the failure" : "Would also be affected if the primary path fails"}</h2>
          {b.affected.clients.length + b.affected.services.length ? <ul className="mt-2 flex flex-col gap-1">{b.affected.clients.map((c) => <li key={c.client_id + c.client}><Link className="font-medium hover:underline" to={`/clients/${c.client_id}`}>{c.client}</Link> <span className="text-[13px] text-muted">{c.location && `${c.location}, `}shares {c.through.join(", ")} on its {c.paths.join(" and ")} path</span></li>)}{b.affected.services.map((s) => <li key={s}>Service {s}</li>)}</ul> : <p className="mt-2 text-muted">No other recorded customer or service uses these devices.</p>}
          {b.affected.sites.length > 0 && <p className="mt-2 text-[13px] text-muted">Sites: {b.affected.sites.join(", ")}</p>}
          {b.shared_devices.length > 0 && <p className="mt-2 text-stale">Primary and backup both use {b.shared_devices.join(", ")}. If it fails, both paths fail.</p>}</section>
        {b.missing.length > 0 && <section className="panel p-4"><h2>Missing information</h2><ul className="mt-2 list-disc pl-5">{b.missing.map((m, i) => <li key={i}>{m}</li>)}</ul><Link className="mt-3 inline-block underline" to={`/clients/${b.client_id}?t=${b.transmission_id}`}>Complete the record</Link></section>}
      </div>
    </div>
  );
}

export function Backups() {
  const q = useGroupQuery<Backup[]>("/backup-intelligence", { refetch: 30_000 }), [params, setParams] = useSearchParams(), [cat, setCat] = useState(""), [s, setS] = useState("");
  const rows = q.data?.filter((b) => (!cat || b.category === cat) && `${b.client} ${b.destination.location}`.toLowerCase().includes(s.toLowerCase()));
  const id = Number(params.get("t")), open = q.data?.find((b) => b.transmission_id === id) ?? rows?.[0];
  useEffect(() => { if (id) document.getElementById(`bk-${id}`)?.scrollIntoView?.({ block: "nearest" }); }, [id, q.isPending]);
  return (
    <Page title="Backup intelligence" intro="What takes over if a primary path fails, and how sure that is. This program never switches a path or changes a device.">
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No primary or backup path is recorded yet. Add one under Network sites or tell it to the assistant.</Empty> : (
        <div className="grid gap-5 lg:grid-cols-[290px_minmax(0,1fr)]">
          <div className="flex flex-col gap-3">
            <input className="input" type="search" aria-label="Find a customer" placeholder="Find a customer or site" value={s} onChange={(e) => setS(e.target.value)} />
            <select className="input" aria-label="Result" value={cat} onChange={(e) => setCat(e.target.value)}><option value="">All results</option>{Object.entries(CATEGORY).map(([k, [t]]) => <option key={k} value={k}>{t} ({q.data!.filter((b) => b.category === k).length})</option>)}</select>
            <ul className="panel max-h-[70dvh] divide-y divide-line overflow-auto">{rows?.map((b) => <li key={b.transmission_id} id={`bk-${b.transmission_id}`}><button className={`block w-full px-3 py-2 text-left ${open === b ? "bg-sunken" : "hover:bg-sunken"}`} aria-current={open === b} onClick={() => setParams({ t: String(b.transmission_id) }, { replace: true })}><span className="font-semibold">{b.client}{b.transmission !== "Main" && ` (${b.transmission})`}</span><span className="block text-[13px]"><Tag value={b.category} /></span></button></li>)}
              {!rows?.length && <li className="px-3 py-2 text-muted">Nothing matches.</li>}</ul>
          </div>
          {open && <Detail key={open.transmission_id} b={open} />}
        </div>)}
    </Page>
  );
}
