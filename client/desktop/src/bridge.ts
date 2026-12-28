/** Calls into the Rust part of the program. The page itself has no network access. */
import { invoke } from "@tauri-apps/api/core";
import type { Options, Reply, Transport } from "@web/api";

export type Status = { url: string | null; pin: string | null; signed_in: boolean; expires_at: number | null; stored: boolean; version: string; log: string };
export type Probe = { url: string; reachable: boolean; trusted: boolean; fingerprint: string; issued_to: string; issued_by: string; valid_until: string; healthy: boolean; version: string; problem: string };
export type Failure = { detail: string; kind: "unreachable" | "timeout" | "certificate" | "answer" | "refused" };
export type Change = { by: string; at: string; changes: Record<string, { old: unknown; new: unknown }>; seen: number };

export const status = () => invoke<Status>("status");
export const probe = (url: string) => invoke<Probe>("probe", { url });
export const connect = (url: string, fingerprint: string | null) => invoke<Probe>("connect", { url, fingerprint });
export const disconnect = () => invoke<void>("disconnect");
export const download = (path: string, name: string) => invoke<string | null>("download", { path, name });
export const setPending = (count: number) => invoke<void>("pending", { count }).catch(() => undefined);
/** Lets the program blink in the Windows task bar until the user looks at it. */
export const attention = () => invoke<void>("attention").catch(() => undefined);

export type Release = { version: string; notes: string; published: string };
/** The newer version on GitHub, or null. */
export const updateCheck = () => invoke<Release | null>("update_check");
export const updateProgress = () => invoke<number>("update_progress");
/** Loads, checks and starts the installer. The program closes if this succeeds. */
export const updateInstall = (version: string) => invoke<void>("update_install", { version });

/** What the rest of the program wants to know about each request. Filled in by sync.ts and Conflict.tsx. */
export const hooks = {
  online: (_ok: boolean, _why?: string) => {},
  changed: (_path: string) => {},
  /** Position in the server's change history that the shown records belong to. 0 = not known. */
  seen: () => 0,
  /** Resolves to true if the user wants to save over the other change. */
  conflict: (_message: string, _c: Change) => Promise.resolve(false),
};

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
export const pauses = { retry: [700, 2500], busy: 3000 };

const keys = new Map<string, string>();
/** The same content gets the same key until the server has answered, also when the user presses the button again. */
function keyFor(id: string): string {
  const k = keys.get(id) ?? crypto.randomUUID();
  keys.set(id, k);
  return k;
}

function identity(path: string, opt: Options): string {
  const form = opt.form ? [...opt.form.entries()].map(([k, v]) => (typeof v === "string" ? [k, v] : [k, v.name, v.size, v.lastModified])) : null;
  return JSON.stringify([path, opt.body ?? null, form]);
}

const quoted = (s: string) => s.replace(/[\r\n]+/g, " ").replaceAll('"', "%22");
/** The form as bytes, in the same way as a browser writes it. */
async function multipart(form: FormData): Promise<[string, Uint8Array]> {
  const line = `----uplinko${crypto.randomUUID().replaceAll("-", "")}`, enc = new TextEncoder(), parts: Uint8Array[] = [];
  for (const [k, v] of form.entries()) {
    parts.push(enc.encode(`--${line}\r\nContent-Disposition: form-data; name="${quoted(k)}"`));
    if (typeof v === "string") parts.push(enc.encode(`\r\n\r\n${v}\r\n`));
    else parts.push(enc.encode(`; filename="${quoted(v.name)}"\r\nContent-Type: ${quoted(v.type) || "application/octet-stream"}\r\n\r\n`), new Uint8Array(await v.arrayBuffer()), enc.encode("\r\n"));
  }
  parts.push(enc.encode(`--${line}--\r\n`));
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  parts.reduce((at, p) => { out.set(p, at); return at + p.length; }, 0);
  return [`multipart/form-data; boundary=${line}`, out];
}

async function once(path: string, method: string, opt: Options, key: string | null, seen: number | null): Promise<Reply> {
  try {
    if (!opt.form) return await invoke<Reply>("api", { method, path, body: opt.body ?? null, key, seen });
    const [type, bytes] = await multipart(opt.form);
    return await invoke<Reply>("upload", bytes, { headers: { "x-path": path, "x-key": key ?? "", "x-type": type } });
  } catch {
    return { status: 0, data: { detail: "The program could not carry out the request", kind: "refused" } satisfies Failure };
  }
}

const gone = (r: Reply) => (r.status === 0 && (r.data as Failure).kind === "unreachable") || r.status === 502 || r.status === 504;
const busy = (r: Reply) => r.status === 409 && (r.data as { detail?: unknown })?.detail === "The same request is still being processed";
const guarded = (path: string, method: string) => method === "PUT" || method === "DELETE" || (method === "POST" && path.startsWith("/transmissions?"));

export const transport: Transport = async (path, method, opt) => {
  const post = method === "POST", id = post ? identity(path, opt) : "", key = post ? keyFor(id) : null;
  const position = guarded(path, method) ? hooks.seen() || null : null;
  let r = await once(path, method, opt, key, position);
  // Reading can always be repeated. Creating can be repeated because of the key. Changing is left to the user, because a lost
  // answer may hide a change that was already made.
  if (method === "GET" || post) for (const pause of pauses.retry) { if (!gone(r)) break; await wait(pause); r = await once(path, method, opt, key, position); }
  for (let i = 0; busy(r) && i < 40; i++) { await wait(pauses.busy); r = await once(path, method, opt, key, position); }
  const f = r.data as Failure | null;
  hooks.online(r.status !== 0 || f?.kind === "refused" || f?.kind === "timeout", f?.detail);
  if (post && r.status !== 0 && !gone(r)) keys.delete(id);

  const c = r.status === 409 ? (r.data as { detail?: { message?: string; conflict?: Change } })?.detail : undefined;
  if (c?.conflict) {
    if (await hooks.conflict(c.message ?? "", c.conflict)) {
      r = await once(path, method, opt, post ? crypto.randomUUID() : null, c.conflict.seen);
    } else {
      hooks.changed(path);
      return { status: 409, data: { detail: "Your change was not saved. The current version of the record is loaded." } };
    }
  }
  if (method !== "GET" && r.status >= 200 && r.status < 300) hooks.changed(path);
  return r;
};
