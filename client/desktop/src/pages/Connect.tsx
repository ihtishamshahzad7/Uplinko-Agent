import { useState, type FormEvent } from "react";
import { Button, ErrorNote, Field, Note } from "@web/ui";
import { connect, probe, type Probe } from "../bridge";

export const NEEDS = [1, 3];
export const oldServer = (v: string) => { const [a, b] = v.split(".").map(Number); return !!v && (a < NEEDS[0] || (a === NEEDS[0] && b < NEEDS[1])); };
const day = (iso: string) => (iso ? new Date(iso).toLocaleDateString("en-GB", { dateStyle: "medium" }) : "not known");

export function Lines() {
  return (
    <svg viewBox="0 0 384 64" className="w-full" aria-hidden="true" fill="none" strokeWidth="4" strokeLinecap="round">
      <path d="M4 14h104c60 0 88 36 148 36h124" stroke="var(--primary)" /><path d="M4 50h104c60 0 88-36 148-36h124" stroke="var(--backup)" strokeDasharray="13 9" />
    </svg>
  );
}

export function ProbeResult({ p, confirmed }: { p: Probe; confirmed?: boolean }) {
  if (!p.reachable) return <Note tone="error">{p.problem || "The server cannot be reached."}</Note>;
  if (p.trusted && p.healthy) return <Note tone="ok">Connected securely. The server runs version {p.version} and is ready. {confirmed ? "Its certificate is the one you confirmed." : "Windows trusts its certificate."}</Note>;
  return p.trusted ? <Note tone="error">{p.problem}</Note> : null;
}

/** First screen: which server. The certificate is checked before anything is sent. */
export function Connect({ initial, onDone, onCancel }: { initial?: string; onDone: () => void; onCancel?: () => void }) {
  const [url, setUrl] = useState(initial ?? ""), [p, setP] = useState<Probe | null>(null), [busy, setBusy] = useState(""), [error, setError] = useState<unknown>(), [same, setSame] = useState(false);
  const act = async (what: string, f: () => Promise<void>) => { setBusy(what); setError(undefined); try { await f(); } catch (e) { setError(e instanceof Error ? e : new Error(String(e))); } setBusy(""); };
  const test = (e?: FormEvent) => { e?.preventDefault(); void act("test", async () => { setP(null); setSame(false); setP(await probe(url)); }); };
  const go = (pin: string | null) => act("go", async () => { await connect(url, pin); onDone(); });
  const unknown = !!p && p.reachable && !p.trusted;
  return (
    <main className="grid min-h-dvh place-items-center p-5">
      <form onSubmit={test} className="flex w-full max-w-md flex-col gap-4">
        <Lines />
        <div><h1>Connect to your server</h1><p className="text-muted">Enter the address of your organization's Uplinko Agent server. The administrator can show it with <code className="font-mono">sudo uplinko-agent client-access</code>.</p></div>
        <Field label="Server address" hint="Only encrypted https:// connections are accepted.">{(id) => <input id={id} className="input font-mono" autoFocus required spellCheck={false} placeholder="https://192.0.2.10:8443" value={url} onChange={(e) => { setUrl(e.target.value); setP(null); }} />}</Field>
        <ErrorNote error={error} />
        {p && <ProbeResult p={p} />}
        {unknown && (
          <section className="panel flex flex-col gap-3 p-4">
            <h2>Is this your server?</h2>
            <p>Windows does not know this certificate. That is normal for a server with its own certificate, but it could also be someone in between. Compare this fingerprint with the one the administrator gives you:</p>
            <pre className="rounded-md bg-sunken p-3 font-mono text-[13px] break-all whitespace-pre-wrap" aria-label="Certificate fingerprint">{p.fingerprint}</pre>
            <p className="text-[13px] text-muted">Issued to {p.issued_to || "no name"}, valid until {day(p.valid_until)}. No data has been sent yet.</p>
            <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={same} onChange={(e) => setSame(e.target.checked)} />I compared the fingerprint and it is the same</label>
            <Button kind="main" disabled={!same || !!busy} onClick={() => go(p.fingerprint)}>{busy === "go" ? "Connecting…" : "Trust this certificate and connect"}</Button>
          </section>)}
        {p?.healthy && oldServer(p.version) && <Note tone="warn">This server runs version {p.version}. This program needs {NEEDS.join(".")}.0 or newer. Ask the administrator to upgrade it.</Note>}
        <div className="flex justify-end gap-2">
          {onCancel && <Button onClick={onCancel}>Cancel</Button>}
          <Button type="submit" kind={p?.healthy ? "plain" : "main"} disabled={!!busy || !url.trim()}>{busy === "test" ? "Testing…" : "Test connection"}</Button>
          {p?.healthy && <Button kind="main" disabled={!!busy || oldServer(p.version)} onClick={() => go(null)}>Continue</Button>}
        </div>
        <p className="text-[13px] text-muted">Designed by DadaDevourer</p>
      </form>
    </main>
  );
}
