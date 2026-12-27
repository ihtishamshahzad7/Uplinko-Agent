import { BaseEdge, Controls, EdgeLabelRenderer, getBezierPath, Handle, MarkerType, MiniMap, Position, ReactFlow, type Edge, type EdgeProps, type Node, type NodeProps } from "@xyflow/react";
import { useMemo, useState } from "react";
import { when, type TopoEdge, type TopoNode, type Topology } from "./api";
import { State } from "./ui";

type DevNode = Node<TopoNode["data"] & { dim?: boolean }, "dev">;
type PathEdge = Edge<{ e: TopoEdge }, "path">;

function Icon({ kind }: { kind: string }) {
  const p = {
    router: <><circle cx="10" cy="10" r="8" /><path d="M6 8h7m-2-2 2 2-2 2M14 12.5H7m2-2-2 2 2 2" /></>,
    switch: <><rect x="1.5" y="5.5" width="17" height="9" rx="1.5" /><path d="M5 11.5v-2M8 11.5v-2M11 11.5v-2M14 11.5v-2" /></>,
    olt: <><rect x="2" y="3" width="6" height="14" rx="1" /><path d="M8 10h4l5-5M12 10l5 5M12 10h5" /></>,
    client: <><path d="M3 17V8l7-5 7 5v9zM8 17v-5h4v5" /></>,
    unknown: <><circle cx="10" cy="10" r="8" strokeDasharray="3 2.5" /><path d="M7.8 8a2.2 2.2 0 1 1 3 2c-.6.3-.8.7-.8 1.4M10 14v.2" /></>,
  }[kind] ?? <rect x="3" y="3" width="14" height="14" rx="2" />;
  return <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{p}</svg>;
}

function DeviceNode({ data, selected }: NodeProps<DevNode>) {
  const unknown = data.kind === "unknown";
  return (
    <div className={`w-[178px] rounded-md border bg-surface px-3 py-2 text-ink ${unknown ? "border-dashed border-unknown" : selected ? "border-ink" : "border-line"} ${data.dim ? "opacity-30" : ""}`}>
      {(["primary", "backup"] as const).map((k, i) => (
        <span key={k}>
          <Handle type="target" position={Position.Left} id={k} style={{ top: i ? "68%" : "32%" }} />
          <Handle type="source" position={Position.Right} id={k} style={{ top: i ? "68%" : "32%" }} />
        </span>
      ))}
      <div className="flex items-start gap-2"><span className="mt-px shrink-0 text-muted"><Icon kind={data.kind} /></span><strong className="font-semibold break-words [overflow-wrap:anywhere]">{data.label}</strong></div>
      {data.status && !unknown && <div className="mt-1 text-[13px]"><State value={data.status} /></div>}
      {data.ports?.map((p) => (
        <div key={p.path + p.name} className={`mt-1 truncate font-mono text-[12px] ${p.path === "primary" ? "text-primary" : "text-backup"}`} title={p.name}>
          {p.name}{p.up === false && <span className="text-down"> down</span>}
        </div>
      ))}
      {data.lans?.map((l) => <div key={l.path} className={`mt-1 font-mono text-[12px] ${l.path === "primary" ? "text-primary" : "text-backup"}`}>{l.cidr}</div>)}
    </div>
  );
}

function PathLine(p: EdgeProps<PathEdge>) {
  const e = p.data!.e;
  const [d, x, y] = getBezierPath(p);
  const text = e.relation === "gap" ? "not known" : e.vlan ? `VLAN ${e.vlan}` : e.vlans?.length ? `VLAN ${e.vlans.slice(0, 3).join(", ")}${e.vlans.length > 3 ? ` +${e.vlans.length - 3}` : ""}` : "";
  return (
    <>
      <BaseEdge path={d} markerEnd={p.markerEnd} style={p.style} interactionWidth={24} />
      {text && (
        <EdgeLabelRenderer>
          <div className="absolute rounded bg-surface px-1.5 text-center font-mono text-[12px] leading-tight whitespace-nowrap" style={{ transform: `translate(-50%,-50%) translate(${x}px,${y}px)`, color: p.style?.stroke as string }}>
            {text}
            <span className="block text-[11px]">
              {e.path !== "neighbor" && e.relation === "link" && e.target !== "client" && <span className="text-muted">{e.verification === "VERIFIED" ? "confirmed " : "not confirmed "}</span>}
              {e.status === "DOWN" && e.relation !== "gap" && <span className="font-semibold text-down">down</span>}
            </span>
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export type Picked = { node?: TopoNode; edge?: TopoEdge };
const nodeTypes = { dev: DeviceNode }, edgeTypes = { path: PathLine };

export function TopologyView({ data, height = 420, search = "", show = "both", wheel = false, onPick }: { data: Topology; height?: number; search?: string; show?: "both" | "primary" | "backup"; wheel?: boolean; onPick?: (p: Picked) => void }) {
  const [picked, pick] = useState<Picked>({}), setPicked = (p: Picked) => { pick(p); onPick?.(p); };
  const { nodes, edges } = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = data.edges.filter((e) => show === "both" || e.path === show || (data.scope !== "client" && (show === "primary" ? e.primary_clients : e.backup_clients)?.length));
    const used = new Set(list.flatMap((e) => [e.source, e.target]));
    const nodes: DevNode[] = data.nodes.filter((n) => show === "both" || used.has(n.id)).map((n) => ({
      id: n.id, type: "dev", position: { x: n.x, y: n.y }, data: { ...n.data, dim: !!q && !n.data.label.toLowerCase().includes(q) }, draggable: true, connectable: false, ariaLabel: n.data.label }));
    const edges: PathEdge[] = list.map((e) => {
      const color = e.relation === "gap" ? "var(--unknown)" : e.path === "neighbor" ? "var(--muted)" : `var(--${e.path})`;
      const h = e.path === "backup" ? "backup" : "primary";
      return { id: e.id, type: "path", source: e.source, target: e.target, sourceHandle: h, targetHandle: h, data: { e }, markerEnd: { type: MarkerType.ArrowClosed, color, width: 16, height: 16 },
        style: { stroke: color, strokeWidth: e.relation === "gap" ? 1.8 : 2.6, strokeDasharray: e.relation === "gap" ? "2 6" : e.path === "backup" ? "10 5" : undefined } };
    });
    return { nodes, edges };
  }, [data, search, show]);
  const { node, edge } = picked;
  const label = (id: string) => data.nodes.find((n) => n.id === id)?.data.label;
  return (
    <div className="panel overflow-hidden">
      <div style={{ height }}>
        <ReactFlow key={data.nodes.map((n) => n.id).join() + show} defaultNodes={undefined} nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} fitView fitViewOptions={{ padding: "28px", maxZoom: 1.05 }} minZoom={0.15}
          onNodeClick={(_, n) => setPicked({ node: data.nodes.find((x) => x.id === n.id) })} onEdgeClick={(_, e) => setPicked({ edge: e.data!.e })} onPaneClick={() => setPicked({})}
          nodesConnectable={false} zoomOnScroll={wheel} preventScrolling={false}>
          <Controls showInteractive={false} />
          {nodes.length > 25 && <MiniMap pannable zoomable ariaLabel="Overview of the whole topology" nodeColor="var(--muted)" maskColor="color-mix(in srgb, var(--ground) 70%, transparent)" style={{ background: "var(--surface)" }} />}
        </ReactFlow>
      </div>
      <div className="min-h-11 border-t border-line px-3 py-2 text-[13px]" aria-live="polite">
        {node ? <span className="flex flex-wrap gap-x-4"><strong>{node.data.label}</strong>{node.data.mgmt && <span className="font-mono">{node.data.mgmt}</span>}<State value={node.data.verification} />{node.data.last_verified && <span>verified {when(node.data.last_verified)}</span>}<span className="text-muted">{node.data.evidence}</span></span>
          : edge ? <span className="flex flex-wrap gap-x-4"><strong>{label(edge.source)} → {label(edge.target)}</strong>{(edge.from_port || edge.to_port) && <span className="font-mono">{edge.from_port || "?"} → {edge.to_port || "?"}</span>}<State value={edge.verification} /><span className="text-muted">{edge.evidence}</span>
            {!!edge.primary_clients?.length && <span>Primary for {edge.primary_clients.slice(0, 6).join(", ")}</span>}{!!edge.backup_clients?.length && <span>Backup for {edge.backup_clients.slice(0, 6).join(", ")}</span>}</span>
          : <span className="text-muted">Select a device or link to see its evidence. "Confirmed" links were seen by the devices themselves. Dotted grey lines are parts of the path that nobody has recorded.</span>}
      </div>
    </div>
  );
}
