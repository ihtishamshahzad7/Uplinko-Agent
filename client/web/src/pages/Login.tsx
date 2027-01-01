import { useState, type FormEvent } from "react";
import { api, ApiError, type User } from "../api";
import { Button, ErrorNote, Field } from "../ui";

/** The password was right, and the server wants the second factor. */
export const wantsCode = (x: unknown) => x instanceof ApiError && !!(x.detail as { second_factor?: boolean } | undefined)?.second_factor;

export function Login({ onDone }: { onDone: (u: User) => void }) {
  const [username, setU] = useState(""), [password, setP] = useState(""), [ask, setAsk] = useState(false), [code, setCode] = useState(""), [error, setError] = useState<unknown>(), [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError(undefined);
    try { onDone(await api<User>("/auth/login", { body: { username: username.trim(), password, ...(ask ? { code } : {}) } })); } catch (x) { if (wantsCode(x) && !ask) setAsk(true); else setError(x); setCode(""); setBusy(false); }
  };
  return (
    <main className="grid min-h-dvh place-items-center p-5">
      <form onSubmit={submit} className="flex w-full max-w-sm flex-col gap-4">
        <svg viewBox="0 0 384 64" className="w-full" aria-hidden="true" fill="none" strokeWidth="4" strokeLinecap="round">
          <path d="M4 14h104c60 0 88 36 148 36h124" stroke="var(--primary)" /><path d="M4 50h104c60 0 88-36 148-36h124" stroke="var(--backup)" strokeDasharray="13 9" />
        </svg>
        <div><h1>Uplinko Agent</h1><p className="text-muted">Sign in to see your network paths.</p></div>
        <Field label="Username">{(id) => <input id={id} className="input" autoComplete="username" autoFocus required value={username} onChange={(e) => { setU(e.target.value); setAsk(false); }} />}</Field>
        <Field label="Password">{(id) => <input id={id} className="input" type="password" autoComplete="current-password" required value={password} onChange={(e) => setP(e.target.value)} />}</Field>
        {ask && <Field label="Code" hint="From your authenticator app, or one of your recovery codes.">{(id) => <input id={id} className="input font-mono" autoComplete="one-time-code" spellCheck={false} maxLength={20} autoFocus required value={code} onChange={(e) => setCode(e.target.value)} />}</Field>}
        <ErrorNote error={error} />
        <Button type="submit" kind="main" disabled={busy}>Sign in</Button>
        <p className="text-[13px] text-muted">Designed by DadaDevourer</p>
      </form>
    </main>
  );
}

export function ChangePassword({ onDone, forced, plain }: { onDone: () => void; forced?: boolean; plain?: boolean }) {
  const [current, setC] = useState(""), [next, setN] = useState(""), [again, setA] = useState(""), [error, setError] = useState<unknown>();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (next !== again) return setError(new Error("The two new passwords are different"));
    try { await api("/auth/password", { body: { current, new: next } }); onDone(); } catch (x) { setError(x); }
  };
  return (
    <div className={forced ? "grid min-h-dvh place-items-center p-5" : ""}>
      <form onSubmit={submit} className="flex w-full max-w-sm flex-col gap-4">
        {!plain && <div><h1>Change password</h1>{forced && <p className="text-muted">Your current password is temporary. Set your own to continue.</p>}</div>}
        <Field label="Current password">{(id) => <input id={id} className="input" type="password" autoComplete="current-password" required value={current} onChange={(e) => setC(e.target.value)} />}</Field>
        <Field label="New password" hint="At least 12 characters.">{(id) => <input id={id} className="input" type="password" autoComplete="new-password" minLength={12} required value={next} onChange={(e) => setN(e.target.value)} />}</Field>
        <Field label="New password again">{(id) => <input id={id} className="input" type="password" autoComplete="new-password" required value={again} onChange={(e) => setA(e.target.value)} />}</Field>
        <ErrorNote error={error} />
        <Button type="submit" kind="main">Change password</Button>
      </form>
    </div>
  );
}
