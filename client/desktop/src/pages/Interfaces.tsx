import { useState } from "react";
import { Link } from "react-router-dom";
import { when } from "@web/api";
import { bits } from "@web/Chart";
import { useGroupQuery } from "@web/ctx";
import { Empty, ErrorNote, Loading, Page, Scroll } from "@web/ui";

const PAGE = 200;

export function Interfaces() {
  const q = useGroupQuery("/interfaces", { refetch: 30_000 }), [s, setS] = useState(""), [dev, setDev] = useState(""), [st, setSt] = useState(""), [more, setMore] = useState(PAGE);
  const rows = q.data?.filter((i) => (!dev || String(i.device_id) === dev) && (!st || (st === "up" ? i.oper_up === true : st === "down" ? i.oper_up === false : st === "errors" ? i.errors_added + i.discards_added > 0 : i.oper_up === null)) && `${i.name} ${i.description} ${i.addresses.join(" ")} ${i.vlans.map((v: number) => `vlan ${v}`).join(" ")}`.toLowerCase().includes(s.toLowerCase())) ?? [];
  const devices = [...new Map(q.data?.map((i) => [i.device_id, i.device])).entries()].sort((a, b) => a[1].localeCompare(b[1]));
  const none = <span className="font-sans text-muted">not measured</span>;
  return (
    <Page title="Interfaces" intro="Ports, VLAN interfaces and tunnels of all devices, as the devices reported them or as someone recorded them.">
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No interfaces yet. They appear when the server reads a device, when you upload a device configuration, or when you add them to a device by hand.</Empty> : <>
        <div className="flex flex-wrap gap-3"><input className="input max-w-xs" type="search" aria-label="Search interfaces" placeholder="Name, address or VLAN" value={s} onChange={(e) => setS(e.target.value)} />
          <select className="input max-w-52" aria-label="Device" value={dev} onChange={(e) => setDev(e.target.value)}><option value="">All devices</option>{devices.map(([i, n]) => <option key={i} value={i}>{n}</option>)}</select>
          <select className="input max-w-48" aria-label="State" value={st} onChange={(e) => setSt(e.target.value)}><option value="">All states</option><option value="up">Up</option><option value="down">Down</option><option value="none">Not measured</option><option value="errors">New errors or discards</option></select>
          <span className="self-center text-muted">{rows.length} of {q.data.length}</span></div>
        <Scroll><table className="tbl"><thead><tr><th>Interface</th><th>Device</th><th>State</th><th>Addresses</th><th>VLANs</th><th>Traffic in</th><th>Traffic out</th><th>New errors</th><th>Read</th></tr></thead><tbody>
          {rows.slice(0, more).map((i) => <tr key={i.id}><td className="font-mono text-[13px]">{i.name}{i.description && <span className="block font-sans text-muted">{i.description}</span>}</td><td><Link className="hover:underline" to={`/devices/${i.device_id}`}>{i.device}</Link></td>
            <td>{i.oper_up === null ? none : i.oper_up ? <span className="font-medium text-live">Up</span> : <span className={i.admin_up === false ? "text-muted" : "font-medium text-down"}>{i.admin_up === false ? "Switched off" : "Down"}</span>}</td>
            <td className="font-mono text-[13px]">{i.addresses.join(", ")}</td><td className="font-mono text-[13px]">{i.vlans.slice(0, 6).join(", ")}{i.vlans.length > 6 && ` +${i.vlans.length - 6}`}</td>
            <td className="font-mono text-[13px] whitespace-nowrap">{i.rx_bps === null ? none : bits(i.rx_bps)}</td><td className="font-mono text-[13px] whitespace-nowrap">{i.tx_bps === null ? none : bits(i.tx_bps)}</td>
            <td className="text-[13px]">{!i.seen_at ? none : i.errors_added || i.discards_added ? <span className="text-down">{i.errors_added} errors, {i.discards_added} discards</span> : "none"}</td>
            <td className="text-[13px] whitespace-nowrap">{i.seen_at ? <>{when(i.seen_at)}{["DOWN", "UNKNOWN", "STALE"].includes(i.device_status) && <span className="block text-stale">may be outdated</span>}</> : <span className="text-muted">Entered by hand</span>}</td></tr>)}
          {!rows.length && <tr><td colSpan={9} className="text-muted">No interface matches these filters.</td></tr>}</tbody></table></Scroll>
        {rows.length > more && <button className="self-start underline" onClick={() => setMore(more + PAGE)}>Show {Math.min(PAGE, rows.length - more)} more</button>}</>}
    </Page>
  );
}
