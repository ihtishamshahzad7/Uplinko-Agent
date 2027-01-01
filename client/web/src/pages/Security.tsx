import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api, when, type User } from "../api";
import { useApp } from "../ctx";
import { RecordForm, type Values } from "../RecordForm";
import { Button, ErrorNote, Field, Loading, Note, Page, Scroll } from "../ui";
import { ChangePassword } from "./Login";

/** Drawn here from rows of 0 and 1, black on white in both themes, so that every phone can read it. */
function Qr({ rows }: { rows: string[] }) {
  const n = rows.length + 8;
  return <svg viewBox={`0 0 ${n} ${n}`} className="w-52 self-start rounded-md" role="img" aria-label="QR code for the authenticator app" shapeRendering="crispEdges"><rect width={n} height={n} fill="#fff" />
    <path fill="#000" d={rows.flatMap((r, y) => [...r].map((c, x) => (c === "1" ? `M${x + 4} ${y + 4}h1v1h-1z` : ""))).join("")} /></svg>;
}

function Codes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [kept, setKept] = useState(false);
  return <div className="flex flex-col gap-3"><Note tone="warn">Write these recovery codes down and keep them away from your phone. Each works once, if you lose the phone. They are shown only now.</Note>
    <ul className="input grid grid-cols-2 gap-x-6 gap-y-1 font-mono select-text" aria-label="Recovery codes">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
    <label className="flex gap-2"><input type="checkbox" checked={kept} onChange={(e) => setKept(e.target.checked)} />I have kept the codes</label><Button kind="main" className="self-start" disabled={!kept} onClick={onDone}>Done</Button></div>;
}

const CodeField = ({ value, set, label = "Code from the app", hint }: { value: string; set: (v: string) => void; label?: string; hint?: string }) =>
  <Field label={label} hint={hint}>{(id) => <input id={id} className="input font-mono" inputMode="text" autoComplete="one-time-code" spellCheck={false} maxLength={20} required autoFocus value={value} onChange={(e) => set(e.target.value)} />}</Field>;

/** Password, then picture and first code, then the recovery codes. */
export function SetUpTwoFactor({ onDone, forced }: { onDone: () => void; forced?: boolean }) {
  const [password, setP] = useState(""), [key, setKey] = useState<{ key: string; qr: string[] } | null>(null), [code, setCode] = useState(""), [codes, setCodes] = useState<string[] | null>(null), [error, setError] = useState<unknown>(), [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError(undefined);
    try { if (!key) setKey(await api("/auth/two-factor/setup", { body: { password } })); else { setCodes((await api<{ recovery_codes: string[] }>("/auth/two-factor/enable", { body: { password, code } })).recovery_codes); setP(""); } } catch (x) { setError(x); setCode(""); }
    setBusy(false);
  };
  const body = codes ? <Codes codes={codes} onDone={onDone} /> : (
    <form onSubmit={submit} className="flex flex-col gap-4">
      {!key ? <Field label="Your password">{(id) => <input id={id} className="input" type="password" autoComplete="current-password" required value={password} onChange={(e) => setP(e.target.value)} />}</Field> : <>
        <p>Scan this with an authenticator app, such as Google Authenticator, Microsoft Authenticator or Aegis.</p><Qr rows={key.qr} />
        <details><summary className="text-muted">Type the key instead</summary><p className="mt-1 font-mono break-all select-text">{key.key.match(/.{1,4}/g)?.join(" ")}</p></details>
        <CodeField value={code} set={setCode} hint="Six digits. The app shows a new code every 30 seconds." /></>}
      <ErrorNote error={error} /><Button type="submit" kind="main" className="self-start" disabled={busy}>{key ? "Turn on" : "Continue"}</Button>
    </form>);
  return forced ? <main className="grid min-h-dvh place-items-center p-5"><div className="flex w-full max-w-sm flex-col gap-4"><div><h1>Two-factor sign-in</h1><p className="text-muted">The administrator of this server requires it. You need your phone.</p></div>{body}</div></main> : body;
}

function TwoFactor() {
  const { user } = useApp(), qc = useQueryClient(), [mode, setMode] = useState<"" | "setup" | "off" | "codes">(""), [codes, setCodes] = useState<string[] | null>(null);
  const again = () => { setMode(""); setCodes(null); void qc.invalidateQueries({ queryKey: ["me"] }); void qc.invalidateQueries({ queryKey: ["sessions"] }); };
  const fields = [{ key: "password", label: "Your password", type: "password" as const, required: true }, { key: "code", label: "Code from the app, or a recovery code", required: true, mono: true }];
  const left = user.recovery_codes_left ?? 0;
  return (
    <section className="panel flex flex-col gap-3 p-4" aria-label="Two-factor sign-in"><h2 className="flex justify-between gap-3">Two-factor sign-in<span className={user.two_factor ? "text-live" : "text-muted"}>{user.two_factor ? "On" : "Off"}</span></h2>
      <p className="text-muted">After the password, the server also asks for a code from your phone. A stolen password alone is then useless.</p>
      {codes ? <Codes codes={codes} onDone={again} /> : mode === "setup" ? <SetUpTwoFactor onDone={again} /> : user.two_factor ? <>
        {left < 4 && <Note tone="warn">{left === 0 ? "No recovery code is left." : left === 1 ? "Only 1 recovery code is left." : `Only ${left} recovery codes are left.`} Make new ones.</Note>}
        <div className="flex flex-wrap gap-2"><Button onClick={() => setMode("codes")}>New recovery codes</Button><Button kind="quiet" onClick={() => setMode("off")}>Turn off</Button></div></>
        : <Button kind="main" className="self-start" onClick={() => setMode("setup")}>Turn on</Button>}
      {mode === "off" && <RecordForm title="Turn two-factor sign-in off?" action="Turn off" initial={{}} fields={fields} onClose={() => setMode("")} submit={(b) => api("/auth/two-factor/disable", { body: b })} onDone={again} />}
      {mode === "codes" && <RecordForm title="New recovery codes" action="Make new codes" initial={{}} fields={fields} onClose={() => setMode("")} submit={(b) => api("/auth/two-factor/recovery-codes", { body: b })} onDone={(r) => setCodes((r as { recovery_codes: string[] }).recovery_codes)} />}
    </section>
  );
}

type Session = { id: number; program: string; address: string; signed_in_at: string; last_seen_at: string | null; ends_at: string; this_one: boolean };
function Sessions() {
  const q = useQuery({ queryKey: ["sessions"], queryFn: () => api<Session[]>("/auth/sessions") }), qc = useQueryClient(), [error, setError] = useState<unknown>();
  const go = async (path: string, method: string) => { setError(undefined); try { await api(path, { method }); } catch (e) { setError(e); } void qc.invalidateQueries({ queryKey: ["sessions"] }); };
  return (
    <section className="flex flex-col gap-2" aria-label="Where you are signed in"><div className="flex flex-wrap items-center justify-between gap-3"><h2>Where you are signed in</h2>{(q.data?.length ?? 0) > 1 && <Button onClick={() => void go("/auth/sessions/end-others", "POST")}>Sign out everywhere else</Button>}</div>
      <ErrorNote error={q.error ?? error} />{q.isPending ? <Loading /> : q.data && <Scroll><table className="tbl"><thead><tr><th>Program</th><th>Address</th><th>Signed in</th><th>Last used</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>
        {q.data.map((s) => <tr key={s.id}><td className="font-semibold">{s.program}{s.this_one && <span className="block text-[13px] font-normal text-muted">This one</span>}</td><td className="font-mono text-[13px]">{s.address}</td><td>{when(s.signed_in_at)}</td><td>{when(s.last_seen_at)}</td><td className="text-right">{!s.this_one && <Button kind="quiet" onClick={() => void go(`/auth/sessions/${s.id}`, "DELETE")}>Sign out</Button>}</td></tr>)}</tbody></table></Scroll>}
    </section>
  );
}

const RULE: [string, string][] = [["off", "Everybody decides"], ["admins", "Required for administrators"], ["all", "Required for everybody"]];
function Rule() {
  const q = useQuery({ queryKey: ["settings"], queryFn: () => api<Values>("/system/settings") }), qc = useQueryClient(), [error, setError] = useState<unknown>();
  const save = async (v: string) => { setError(undefined); const { fixed: _fixed, ...now } = q.data!; try { await api("/system/settings", { method: "PUT", body: { ...now, require_two_factor: v } }); } catch (e) { setError(e); } void qc.invalidateQueries({ queryKey: ["settings"] }); };
  return <section className="panel flex flex-col gap-3 p-4" aria-label="Rule for the whole server"><h2>Rule for the whole server</h2>{q.data && <Field label="Two-factor sign-in" hint="Who has to use it sets it up at the next step they take. Update all Windows programs to 1.3.0 first; older ones cannot ask for the code.">{(id) => <select id={id} className="input" value={q.data.require_two_factor} onChange={(e) => void save(e.target.value)}>{RULE.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>}</Field>}<ErrorNote error={q.error ?? error} /></section>;
}

export function Security({ onDone }: { onDone: () => void }) {
  const { user } = useApp(), [pw, setPw] = useState(false);
  if ((user as User).two_factor === undefined) return <Page title="Sign-in and security"><Note>This server is older than 1.6.0. Only the password can be changed.</Note><ChangePassword onDone={onDone} /></Page>;
  return (
    <Page title="Sign-in and security">
      <div className="grid items-start gap-4 xl:grid-cols-2"><TwoFactor />
        <section className="panel flex flex-col gap-3 p-4" aria-label="Password"><h2>Password</h2>{pw ? <ChangePassword plain onDone={() => { setPw(false); onDone(); }} /> : <><p className="text-muted">A new password signs you out everywhere else.</p><Button className="self-start" onClick={() => setPw(true)}>Change password</Button></>}</section>
        {user.permissions.includes("system.manage") && <Rule />}</div>
      <Sessions />
    </Page>
  );
}
