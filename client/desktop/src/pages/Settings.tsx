import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { activity, api, when } from "@web/api";
import { useApp } from "@web/ctx";
import { AiModels, ServerUpdate } from "@web/pages/Server";
import { Button, Confirm, ErrorNote, Page } from "@web/ui";
import { probe, status, type Probe } from "../bridge";
import { syncNow, useSync } from "../sync";
import { UpdateBox } from "../Update";
import { ProbeResult } from "./Connect";

type Sys = { version?: string; ai: { running: boolean; installed: boolean; model: string }; voice: { installed: boolean; model: string } };
const Box = ({ title, children }: { title: string; children: ReactNode }) => <section className="panel flex flex-col gap-3 p-4"><h2>{title}</h2>{children}</section>;
const Facts = ({ rows }: { rows: [string, ReactNode][] }) => <dl className="grid gap-x-8 gap-y-2 sm:grid-cols-2">{rows.map(([k, v]) => <div key={k}><dt className="text-[13px] text-muted">{k}</dt><dd className="break-words select-text">{v}</dd></div>)}</dl>;

export function Settings({ theme, setTheme, onChange }: { theme: string; setTheme: (t: string) => void; onChange: () => void }) {
  const { user } = useApp(), s = useSync(), st = useQuery({ queryKey: ["client-status"], queryFn: status, staleTime: 0 }), sys = useQuery({ queryKey: ["sys"], queryFn: () => api<Sys>("/system/status"), refetchInterval: 60_000 });
  const [p, setP] = useState<Probe | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState<unknown>(), [ask, setAsk] = useState(false);
  const test = async () => { setBusy(true); setP(null); setError(undefined); try { setP(await probe(st.data!.url!)); } catch (e) { setError(new Error(String(e))); } setBusy(false); };
  return (
    <Page title="Settings">
      <div className="grid gap-4 xl:grid-cols-2">
        <UpdateBox />
        {user.permissions.includes("system.manage") && <ServerUpdate />}
        <Box title="Server">
          <Facts rows={[["Address", <span className="font-mono text-[13px]">{st.data?.url}</span>], ["Certificate", st.data?.pin ? "Confirmed by you" : "Trusted by Windows"], ...(st.data?.pin ? [["Fingerprint (SHA-256)", <span className="font-mono text-[12px] break-all">{st.data.pin}</span>] as [string, ReactNode]] : [])]} />
          {p && <ProbeResult p={p} confirmed={!!st.data?.pin} />}<ErrorNote error={error} />
          <div className="flex flex-wrap gap-2"><Button disabled={busy || !st.data?.url} onClick={test}>{busy ? "Testing…" : "Test connection"}</Button><Button onClick={() => setAsk(true)}>Change server</Button></div>
        </Box>
        <Box title="Session">
          <Facts rows={[["Signed in as", `${user.full_name || user.username} (${user.tenant ? "client account" : user.role})`], ["Organization", user.tenant ?? "Own team"], ["Two-factor sign-in", user.two_factor ? "On" : "Off"], ["Ends", st.data?.expires_at ? new Date(st.data.expires_at * 1000).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "not known"],
            ["Kept", st.data?.stored ? "In the Windows Credential Manager" : "Only until the program closes"], ["Allowed", user.permissions.map((x) => ({ "records.read": "read", "records.write": "change records", "alerts.ack": "acknowledge alerts", "assistant.use": "assistant", "monitoring.manage": "monitoring", "groups.manage": "networks", "secrets.use": "secrets", "system.manage": "administration" })[x] ?? x).join(", ")]]} />
          <div className="flex flex-wrap gap-x-4 gap-y-2"><Link className="underline" to="/password">Password, two-factor sign-in and sessions</Link>{user.tenant_id !== null && <Link className="underline" to="/account">Our account</Link>}<Link className="underline" to="/groups">Networks and approved addresses</Link><Link className="underline" to="/history">Change history</Link></div>
        </Box>
        <Box title="Synchronisation">
          <Facts rows={[["State", s.phase === "retry" ? <span className="text-down">Failed, trying again</span> : s.phase === "ok" ? "Up to date" : "Working"], ["Last success", s.last ? s.last.toLocaleTimeString("en-GB") : "none yet"], ["Position in the change history", s.position || "none"], ["Problem", s.problem || "none"]]} />
          <Button className="self-start" onClick={() => void syncNow()}>Synchronise now</Button>
          {s.recent.length > 0 && <details><summary className="text-muted">Changes received since the start <span>{s.recent.length}</span></summary><ul className="mt-2 max-h-56 overflow-auto text-[13px]">{s.recent.map((c) => <li key={c.id}>{when(c.at)}: {c.by}, {activity({ ...c, id: c.id })}</li>)}</ul></details>}
          <p className="text-[13px] text-muted">The server holds the records. This computer keeps them in memory only, while the program is open.</p>
        </Box>
        <Box title="Server services">
          {sys.data ? <Facts rows={[["AI model", sys.data.ai.installed ? `${sys.data.ai.model}, ready` : sys.data.ai.running ? `${sys.data.ai.model} is not installed on the server` : "Not running on the server"], ["Speech to text", sys.data.voice.installed ? "Ready" : "Not installed on the server"]]} /> : <p className="text-muted">{sys.error ? "Not available" : "Loading…"}</p>}
        </Box>
        {user.permissions.includes("system.manage") && <AiModels />}
        <Box title="This program">
          <Facts rows={[["Version", st.data?.version], ["Technical log", <span className="font-mono text-[12px] break-all">{st.data?.log}</span>]]} />
          <p className="text-[13px] text-muted">The log has times, request paths and results. It has no names, searches, passwords or contents.</p>
          <Button className="self-start" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? "Use the light theme" : "Use the dark theme"}</Button>
          <p className="text-[13px] text-muted">Designed by DadaDevourer</p>
        </Box>
      </div>
      {ask && <Confirm title="Change server?" text="You are signed out on this computer. Nothing on the server is changed." action="Change server" onClose={() => setAsk(false)} onYes={async () => onChange()} />}
    </Page>
  );
}
