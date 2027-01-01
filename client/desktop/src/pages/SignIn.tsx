import { useState, type FormEvent } from "react";
import { api, type User } from "@web/api";
import { wantsCode } from "@web/pages/Login";
import { Button, ErrorNote, Field, Note } from "@web/ui";
import { Lines } from "./Connect";

export function SignIn({ url, notice, onDone, onChange }: { url: string; notice: string; onDone: (u: User) => void; onChange: () => void }) {
  const [username, setU] = useState(""), [password, setP] = useState(""), [ask, setAsk] = useState(false), [code, setCode] = useState(""), [error, setError] = useState<unknown>(), [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError(undefined);
    try { onDone(await api<User>("/auth/login", { body: { username: username.trim(), password, ...(ask ? { code } : {}) } })); } catch (x) { if (wantsCode(x)) { if (ask) setError(x); setAsk(true); } else { setError(x); setP(""); setAsk(false); } setCode(""); setBusy(false); }
  };
  return (
    <main className="grid min-h-dvh place-items-center p-5">
      <form onSubmit={submit} className="flex w-full max-w-sm flex-col gap-4">
        <Lines />
        <div><h1>Uplinko Agent</h1><p className="text-muted">Sign in with the account from your administrator.</p></div>
        {notice && <Note tone="warn">{notice}</Note>}
        <Field label="Username">{(id) => <input id={id} className="input" autoComplete="off" spellCheck={false} autoFocus required value={username} onChange={(e) => { setU(e.target.value); setAsk(false); }} />}</Field>
        <Field label="Password">{(id) => <input id={id} className="input" type="password" autoComplete="off" required value={password} onChange={(e) => setP(e.target.value)} />}</Field>
        {ask && <Field label="Code" hint="From your authenticator app, or one of your recovery codes.">{(id) => <input id={id} className="input font-mono" autoComplete="one-time-code" spellCheck={false} maxLength={20} autoFocus required value={code} onChange={(e) => setCode(e.target.value)} />}</Field>}
        <ErrorNote error={error} />
        <Button type="submit" kind="main" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
        <p className="flex flex-wrap items-center justify-between gap-2 text-[13px] text-muted"><span className="font-mono break-all">{url}</span><button type="button" className="underline" onClick={onChange}>Change server</button></p>
        <p className="text-[13px] text-muted">Your password is not stored on this computer.</p>
      </form>
    </main>
  );
}
