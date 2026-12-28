import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import { api, when, type Row } from "../api";
import { useApp, useGroupQuery } from "../ctx";
import { RecordForm, type F, type Values } from "../RecordForm";
import { AiModels, ServerUpdate } from "./Server";
import { Button, Empty, ErrorNote, Field, Loading, Note, Page, Scroll } from "../ui";

function SettingsForm({ title, intro, fields, values, save }: { title: string; intro: string; fields: F[]; values: Values; save: (v: Values) => Promise<unknown> }) {
  const [v, setV] = useState<Values>(values), [error, setError] = useState<unknown>(), [done, setDone] = useState(false);
  const submit = async (e: FormEvent) => { e.preventDefault(); setError(undefined); setDone(false); try { await save(Object.fromEntries(fields.map((f) => [f.key, f.type === "number" ? Number(v[f.key]) : v[f.key]]))); setDone(true); } catch (x) { setError(x); } };
  return (
    <form onSubmit={submit} className="panel flex flex-col gap-4 p-4"><div><h2>{title}</h2><p className="text-muted">{intro}</p></div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{fields.map((f) => f.type === "check" ? <label key={f.key} className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={v[f.key]} onChange={(e) => setV({ ...v, [f.key]: e.target.checked })} /><span>{f.label}{f.hint && <span className="block text-[13px] text-muted">{f.hint}</span>}</span></label>
        : <Field key={f.key} label={f.label} hint={f.hint}>{(id) => f.type === "select" ? <select id={id} className="input" value={v[f.key]} onChange={(e) => setV({ ...v, [f.key]: e.target.value })}>{f.options!.map(([o, t]) => <option key={o} value={o}>{t}</option>)}</select> : <input id={id} className="input font-mono" inputMode="numeric" pattern="[0-9]*" required value={v[f.key]} onChange={(e) => setV({ ...v, [f.key]: e.target.value })} />}</Field>)}</div>
      <ErrorNote error={error} />{done && <Note tone="ok">Saved. Monitoring uses the new values from its next check.</Note>}
      <Button type="submit" kind="main" className="self-end">Save</Button></form>
  );
}

export function Settings() {
  const { group, user } = useApp(), admin = user.role === "admin", qc = useQueryClient();
  const mon = useGroupQuery<Values>("/monitoring/config"), sys = useQuery({ queryKey: ["settings"], queryFn: () => api<Values>("/system/settings"), enabled: admin });
  return (
    <Page title="Settings">
      <ErrorNote error={mon.error ?? sys.error} />
      {mon.data ? <SettingsForm title={`Monitoring of ${group!.name}`} intro="Applies to this group only." values={mon.data} save={async (b) => { await api(`/monitoring/config?group_id=${group!.id}`, { method: "PUT", body: b }); qc.invalidateQueries(); }} fields={[
        { key: "poll_interval_seconds", label: "Check every (seconds)", type: "number", hint: "15 to 3600" }, { key: "down_after_failures", label: "Failed checks before DOWN", type: "number", hint: "One failed check is never called an outage." },
        { key: "retries", label: "Retries within one check", type: "number" }, { key: "timeout_seconds", label: "Timeout (seconds)", type: "number" }, { key: "full_collect_every", label: "Full reading every N checks", type: "number", hint: "Includes VLANs, routes, ARP and neighbours." },
        { key: "wg_handshake_max_age", label: "WireGuard handshake limit (seconds)", type: "number", hint: "At least 130; peers renew about every two minutes." }, { key: "history_interval_seconds", label: "Store a measurement every (seconds)", type: "number", hint: "60 to 3600. Shorter needs more disk space." }, { key: "renew_reminder_days", label: "Remind before a certificate expires (days)", type: "number" }, { key: "enabled", label: "Monitor this group", type: "check" }, { key: "lan_test_enabled", label: "Run end-to-end tests", type: "check", hint: "The router pings the client's LAN test address." }]} /> : <Loading />}
      {sys.data && <SettingsForm title="Whole server" intro="Applies to all groups." values={sys.data} save={async (b) => { await api("/system/settings", { method: "PUT", body: b }); qc.invalidateQueries(); }} fields={[
        { key: "session_hours", label: "Sign-in lasts (hours)", type: "number" },
        { key: "event_retention_days", label: "Keep events and alerts (days)", type: "number" }, { key: "audio_retention_days", label: "Keep recordings (days)", type: "number", hint: "0 deletes each recording right after it becomes text." }, { key: "conversation_retention_days", label: "Keep assistant chats (days)", type: "number", hint: "0 never saves them. Each client can also turn saving off." }, { key: "measurement_retention_days", label: "Keep measurements (days)", type: "number", hint: "Traffic, processor, memory and response times." }, { key: "syslog_retention_days", label: "Keep device logs (days)", type: "number" }]} />}
      {admin && <div className="grid gap-4 xl:grid-cols-2"><ServerUpdate /><AiModels /></div>}
      {sys.data && <p className="text-[13px] text-muted">Set on the server in /etc/uplinko-agent/uplinko.env: AI model {sys.data.fixed.ai_model}, speech model {sys.data.fixed.voice_model}, LibreNMS {sys.data.fixed.librenms}.</p>}
    </Page>
  );
}

function Part({ name, ok, children }: { name: string; ok: boolean | null; children: ReactNode }) {
  return <section className="panel p-4"><h2 className="flex justify-between gap-3">{name}{ok !== null && <span className={ok ? "text-live" : "text-down"}>{ok ? "Working" : "Not working"}</span>}</h2><div className="mt-1 text-muted">{children}</div></section>;
}

export function Health() {
  const q = useQuery({ queryKey: ["health"], queryFn: () => api<Values>("/system/health"), refetchInterval: 15_000 }), h = q.data;
  return (
    <Page title="Server health" intro={h && `Uplinko Agent ${h.version}`}>
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : h && <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Part name="Database" ok={h.database.ok}>{h.database.size_mb} MB, answers in {h.database.response_ms} ms</Part>
        <Part name="Monitoring" ok={h.monitor.running}>Last active {when(h.monitor.last_seen)}{`; ${h.monitor.scheduled} targets scheduled`}{h.monitor.behind_seconds > 30 && `, ${h.monitor.behind_seconds} s behind`}</Part>
        <Part name="AI assistant" ok={h.ai.running && h.ai.installed}>{h.ai.model}{!h.ai.running ? ": the service is not running" : !h.ai.installed ? ": the model is not installed" : ""}. Monitoring does not depend on it.</Part>
        <Part name="Speech to text" ok={h.voice.installed}>Model {h.voice.model}{!h.voice.installed && " is not installed"}</Part>
        <Part name="Processor and memory" ok={h.server.load < h.server.cpus * 1.5 && h.server.memory.used_pct < 95}>Load {h.server.load.toFixed(1)} on {h.server.cpus} cores; {h.server.memory.used_pct}% of {h.server.memory.total_gb} GB memory used</Part>
        <Part name="Disk" ok={h.server.disk.used_pct < 90}>{h.server.disk.used_pct}% of {h.server.disk.total_gb} GB used</Part>
        <Part name="Backups" ok={h.backup.available ? h.backup.files.length > 0 : null}>{h.backup.files.length ? `Newest ${when(new Date(h.backup.files[0].at * 1000).toISOString())}` : "None yet"}</Part>
        <Part name="Device logs" ok={h.syslog.enabled ? h.syslog.running : null}>{h.syslog.enabled ? `${h.syslog.known_sources ?? 0} known senders, ${h.syslog.stored ?? 0} messages stored since the start${h.syslog.dropped ? `, ${h.syslog.dropped} over the limit` : ""}` : "Not turned on (optional)"}</Part>
        <Part name="LibreNMS" ok={null}>{h.librenms ? "Connected as an extra source" : "Not configured (optional)"}</Part>
      </div>}
      {h && !(h.ai.installed && h.voice.installed) && <Note tone="warn">Install missing models on the server with <code className="font-mono">sudo uplinko-agent models</code>.</Note>}
    </Page>
  );
}

export function Backup() {
  const qc = useQueryClient(), [error, setError] = useState<unknown>(), [restore, setRestore] = useState<Row | null>(null);
  const q = useQuery({ queryKey: ["backups"], queryFn: () => api<Values>("/system/backups"), refetchInterval: 4_000 }), b = q.data;
  const busy = b?.waiting || b?.status?.state === "running";
  const start = async () => { setError(undefined); try { await api("/system/backups", { method: "POST" }); } catch (e) { setError(e); } qc.invalidateQueries({ queryKey: ["backups"] }); };
  return (
    <Page title="Backup and restore" intro="Encrypted copies of the database, settings and certificate. One is written every night; the newest 14 are kept." actions={<Button kind="main" disabled={busy || !b?.available} onClick={start}>Back up now</Button>}>
      <ErrorNote error={error ?? (restore ? null : q.error)} />
      {b && !b.available && <Note tone="warn">The host service is not installed, so backups can only be made on the server with <code className="font-mono">sudo uplinko-agent backup</code>.</Note>}
      {busy && <Note>{b!.status?.action === "restore" ? "Restoring. The page will be unavailable for about a minute." : "Working on the backup."}</Note>}
      {!busy && b?.status && <Note tone={b.status.state === "done" ? "ok" : "error"}>{b.status.message}</Note>}
      {q.isPending ? <Loading /> : !b?.files.length ? <Empty>No backups yet.</Empty> : <Scroll><table className="tbl"><thead><tr><th>File</th><th>Written</th><th>Size</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>
        {b.files.map((f: Values) => <tr key={f.name}><td className="font-mono text-[13px]">{f.name}</td><td>{when(new Date(f.at * 1000).toISOString())}</td><td>{(f.size / 1024).toFixed(0)} KB</td><td className="text-right"><Button kind="quiet" disabled={busy} onClick={() => setRestore({ id: 0, name: f.name })}>Restore</Button></td></tr>)}</tbody></table></Scroll>}
      <p className="max-w-[70ch] text-[13px] text-muted">The files are in /var/backups/uplinko-agent. Copy them and the key /etc/uplinko-agent/backup.key to another machine; without the key they cannot be opened.</p>
      {restore && <RecordForm title="Restore this backup?" action="Replace all data" initial={{}} onClose={() => setRestore(null)} submit={(v) => api("/system/restore", { body: { file: restore.name, password: v.password } })}
        fields={[{ key: "password", label: "Your password", type: "password", required: true, hint: `All current data is replaced with ${restore.name}. The current state is backed up first.` }]} />}
    </Page>
  );
}
