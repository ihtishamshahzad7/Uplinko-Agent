export type Issue = { level: "error" | "question" | "warning"; field: string; message: string; options: string[] };
export type Hop = { device: string; ingress: string; egress: string };
export type PathDraft = { hops: Hop[]; vlan: number | null; lan: string; probe_ip: string; next_hop: string };
export type Draft = { client: string; name: string; organization: string; client_code: string; location: string; primary: PathDraft; backup: PathDraft; notes: string; custom: Record<string, string>; new_devices: string[] };
export type User = { id: number; username: string; full_name: string; role: "admin" | "engineer" | "operator" | "viewer"; permissions: string[]; is_active: boolean; must_change_password: boolean; group_ids: number[]; tenant_id: number | null; tenant: string | null; last_login_at: string | null; two_factor?: boolean; must_set_two_factor?: boolean; recovery_codes_left?: number | null };
export type Group = { id: number; name: string; description: string; authorized_networks: string[]; requested_networks: string[]; tenant_id: number | null; tenant: string | null; custom: Record<string, string>; clients: number; devices: number; transmissions: number };
export type Kind = "primary" | "backup";
export type TopoNode = { id: string; x: number; y: number; data: { kind: string; label: string; vendor?: string; status: string; evidence?: string; verification: string; device_id?: number; mgmt?: string; last_verified?: string | null; ports?: { name: string; path: Kind; up: boolean | null }[]; lans?: { path: Kind; cidr: string }[] } };
export type TopoEdge = { id: string; source: string; target: string; path: Kind | "neighbor"; relation: "link" | "gap"; status?: string; verification: string; evidence: string; from_port?: string; to_port?: string; vlan?: number | null; vlans?: number[]; primary_clients?: string[]; backup_clients?: string[] };
export type PathInfo = { id: number; kind: Kind; vlan: number | null; lan: string; next_hop: string; status: string; confidence: string; failed_at: string; source_ref: string; last_healthy_at: string | null; status_evidence: string[]; verification: string; complete: boolean; verification_evidence: { ok: boolean | null; text: string }[]; source: string; checked_at: string | null; last_verified_at: string | null; hops: { device: string | null; unknown: boolean; ingress: string; egress: string }[] };
export type Topology = { scope: string; client?: string; client_id?: number; transmission?: string; transmission_id?: number; nodes: TopoNode[]; edges: TopoEdge[]; paths?: PathInfo[]; missing?: Kind[]; unknown_segments?: number; clients?: number };
export type Assessment = { headline: string; action: string; severity: "critical" | "major" | "minor" | "none" };
export type Tx = { id: number; group_id: number; name: string; client: string; client_id: number; client_code: string; location_id: number | null; verification_state: string; source: string; source_ref: string; updated_at: string; notes: string; custom: Record<string, string>; assessment: Assessment;
  paths: Partial<Record<Kind, { status: string; confidence: string; failed_at: string; vlan: number | null; lan: string; verification: string; complete: boolean; devices: string[]; checked_at: string | null; last_healthy_at: string | null }>> };
/* eslint-disable-next-line @typescript-eslint/no-explicit-any */
export type Row = Record<string, any> & { id: number };

export class ApiError extends Error {
  constructor(public status: number, message: string, public issues: Issue[] = [], public detail?: unknown) { super(message); }
}

function describe(detail: unknown, status: number): [string, Issue[]] {
  if (typeof detail === "string") return [detail, []];
  if (Array.isArray(detail)) // request validation: name the field and the problem
    return [detail.map((d) => `${(d.loc ?? []).slice(1).join(" ").replaceAll("_", " ")}: ${String(d.msg).replace("Value error, ", "")}`.replace(/^: /, "")).join(". "), []];
  if (detail && typeof detail === "object" && "message" in detail) {
    const d = detail as { message: string; issues?: Issue[] };
    return [d.message, d.issues ?? []];
  }
  return [status === 502 || status === 504 ? "The server is not answering. Try again in a minute." : `The request failed (${status})`, []];
}

export type Options = { method?: string; body?: unknown; form?: FormData };
/** Status 0 means that no answer arrived. */
export type Reply = { status: number; data: unknown };
export type Transport = (path: string, method: string, opt: Options) => Promise<Reply>;

const browser: Transport = async (path, method, opt) => {
  let r: Response;
  try {
    r = await fetch(`/api${path}`, {
      method,
      headers: { "X-Requested-With": "uplinko", ...(opt.body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: opt.form ?? (opt.body !== undefined ? JSON.stringify(opt.body) : undefined),
      credentials: "same-origin",
    });
  } catch {
    return { status: 0, data: null };
  }
  return { status: r.status, data: r.status === 204 ? null : await r.json().catch(() => null) };
};
let transport = browser;
/** The desktop client sends the same requests through its own secure connection. */
export const setTransport = (t: Transport) => { transport = t; };

export async function api<T = unknown>(path: string, opt: Options = {}): Promise<T> {
  const { status, data } = await transport(path, opt.method ?? (opt.body !== undefined || opt.form ? "POST" : "GET"), opt);
  const detail = (data as { detail?: unknown } | null)?.detail;
  if (status === 0) throw new ApiError(0, typeof detail === "string" ? detail : "The server cannot be reached. Check your connection.");
  if (status === 204) return undefined as T;
  if (status < 200 || status >= 300) {
    if (status === 401 && path !== "/auth/me" && path !== "/auth/login") window.dispatchEvent(new Event("uplinko:signed-out"));
    throw new ApiError(status, ...describe(detail, status), detail);
  }
  return data as T;
}

export const emptyPath = (): PathDraft => ({ hops: [], vlan: null, lan: "", probe_ip: "", next_hop: "" });
export const emptyDraft = (): Draft => ({ client: "", name: "Main", organization: "", client_code: "", location: "", primary: emptyPath(), backup: emptyPath(), notes: "", custom: {}, new_devices: [] });

export function when(t: string | null | undefined): string {
  if (!t) return "never";
  const d = new Date(t), s = Math.round((Date.now() - d.getTime()) / 1000);
  if (s >= 0 && s < 60) return "just now";
  if (s >= 0 && s < 3600) return `${Math.floor(s / 60)} min ago`;
  const today = d.toDateString() === new Date().toDateString();
  return d.toLocaleString("en-GB", today ? { hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** "create notes" becomes "create note"; names such as "secret_viewed" already say what they are about. */
export const activity = (a: Row) => a.action.includes("_") || a.action === "login" ? a.action.replaceAll("_", " ") : `${a.action} ${a.object_type.replaceAll("_", " ").replace(/s$/, "")}`;
