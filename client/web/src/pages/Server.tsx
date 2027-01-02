import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, ApiError, when } from "../api";
import { RecordForm } from "../RecordForm";
import { Button, ErrorNote, Field, Loading, Note } from "../ui";

const Old = ({ error }: { error: unknown }) => (error instanceof ApiError && error.status === 404 ? <Note>This server is older than 1.5.0. Upgrade it once on the server itself, as the README describes. After that, the button here does it.</Note> : <ErrorNote error={error} />);
type Update = { available: boolean; current: string; latest: string; newer: boolean; checked_at: number | null; error: string; waiting: boolean; status: { action: string; state: "running" | "done" | "failed"; at: number; message: string } | null };

/** Administrators only. The server loads the new version from GitHub itself, after a backup. */
export function ServerUpdate() {
  const qc = useQueryClient(), [error, setError] = useState<unknown>(), [ask, setAsk] = useState(false);
  const q = useQuery({ queryKey: ["server-update"], queryFn: () => api<Update>("/system/update"), refetchInterval: (x) => (x.state.data?.waiting || x.state.data?.status?.state === "running" || x.state.error ? 3000 : 60_000) }), u = q.data;
  const busy = !!u && (u.waiting || u.status?.state === "running"), again = () => qc.invalidateQueries({ queryKey: ["server-update"] });
  const go = async (path: string) => { setError(undefined); try { await api(path, { method: "POST" }); } catch (e) { setError(e); } void again(); };
  return (
    <section className="panel flex flex-col gap-3 p-4" aria-label="Server version"><h2>Server version</h2>
      {q.isPending ? <Loading /> : !u ? <Old error={q.error} /> : <>
        <p>The server runs <b>{u.current}</b>.{u.latest && !u.newer && " It is the newest version."}{u.newer && <> Version <b>{u.latest}</b> is on GitHub.</>}{u.checked_at && <span className="text-muted"> Checked {when(new Date(u.checked_at * 1000).toISOString())}.</span>}</p>
        {!u.available && <Note tone="warn">The host service is not installed, so the server can only be updated on the server itself.</Note>}
        {q.error ? <Note>The server is restarting. This page continues by itself.</Note> : u.status?.state === "running" ? <Note>{u.status.action === "models" ? "The AI models are being loaded. This can take an hour." : "A backup is made, then the new version is built and started. This takes about 5 to 15 minutes, and the server is unavailable for a short time."}</Note>
          : u.waiting ? <Note>Looking on GitHub…</Note> : u.status && <Note tone={u.status.state === "done" ? "ok" : "error"}>{u.status.message}</Note>}
        {u.error && <Note tone="warn">{u.error}</Note>}<ErrorNote error={error} />
        <div className="flex flex-wrap gap-2"><Button disabled={busy || !u.available} onClick={() => void go("/system/update/check")}>Look for a new version</Button>{u.newer && <Button kind="main" disabled={busy} onClick={() => setAsk(true)}>Update the server to {u.latest}</Button>}</div>
      </>}
      {ask && u && <RecordForm title={`Update the server to ${u.latest}?`} action="Update now" initial={{}} onClose={() => { setAsk(false); void again(); }} submit={(v) => api("/system/update", { body: { version: u.latest, password: v.password } })}
        fields={[{ key: "password", label: "Your password", type: "password", required: true, hint: "All records are kept. An encrypted backup is made and checked before anything is changed. Everybody is disconnected for a short time." }]} />}
    </section>
  );
}

type Model = { provider: "ollama" | "openai"; url: string; model: string; think: boolean; external: boolean; key?: string; has_key?: boolean };
type State = { model: string; running: boolean; installed: boolean; external: boolean };
type Ai = { models: Model[]; embedding: string; default: string; fast?: string; state: { models: State[]; embedding: { model: string; installed: boolean } } };
const PLACE = ["Primary", "Second", "Fallback"];

/** Administrators only. Which language models are used, in which order. */
export function AiModels() {
  const qc = useQueryClient(), q = useQuery({ queryKey: ["ai-models"], queryFn: () => api<Ai>("/system/ai") });
  const [edit, setEdit] = useState<Model[] | null>(null), [embedding, setEmbedding] = useState(""), [fast, setFast] = useState<string | null>(null), [error, setError] = useState<unknown>(), [done, setDone] = useState(""), [tests, setTests] = useState<Record<number, string>>({}), [busy, setBusy] = useState(false);
  if (!q.data) return <section className="panel p-4"><h2>AI models</h2>{q.error ? <Old error={q.error} /> : <Loading />}</section>;
  const a = q.data, list = edit ?? (a.models.length ? a.models : [{ provider: "ollama", url: "", model: a.default, think: false, external: false } as Model]);
  const change = (n: number, x: Partial<Model>) => { setDone(""); setEdit(list.map((m, i) => (i === n ? { ...m, ...x } : m))); };
  const clean = (m: Model) => ({ provider: m.provider, url: m.url, model: m.model, think: m.think, external: m.external, key: m.key ?? "" });
  const work = async (f: () => Promise<void>) => { setBusy(true); setError(undefined); setDone(""); try { await f(); } catch (e) { setError(e); } setBusy(false); };
  const save = () => work(async () => { await api("/system/ai", { method: "PUT", body: { models: list.map(clean), embedding: edit && embedding ? embedding : a.embedding, ...(a.fast === undefined ? {} : { fast: (fast ?? a.fast).trim() || "off" }) } }); setFast(null); setEdit(null); setEmbedding(""); setDone("Saved."); await qc.invalidateQueries({ queryKey: ["ai-models"] }); });
  const test = (n: number) => work(async () => { setTests((t) => ({ ...t, [n]: "Testing…" })); const r = await api<{ ok: boolean; seconds: number; detail: string }>("/system/ai/test", { body: clean(list[n]) }).catch((e: Error) => ({ ok: false, seconds: 0, detail: e.message })); setTests((t) => ({ ...t, [n]: r.ok ? `Works, ${r.seconds} s` : r.detail })); });
  return (
    <section className="panel flex flex-col gap-3 p-4" aria-label="AI models"><div><h2>AI models</h2><p className="text-[13px] text-muted">Tried in this order; the next one is used when one does not answer. A service outside your network gets only general questions, without any of your records.</p></div>
      <ol className="flex flex-col gap-4">{list.map((m, n) => { const s = a.state.models[n]; return <li key={n} className="flex flex-col gap-2 border-t border-line pt-3">
        <p className="flex flex-wrap justify-between gap-2"><b>{PLACE[n] ?? `Number ${n + 1}`}</b><span className="text-[13px] text-muted">{tests[n] ?? (!edit && s ? (!s.running ? "The service is not running" : s.installed ? (s.external ? "External" : "Installed") : "Not installed on the server") : "")}</span></p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Service">{(id) => <select id={id} className="input" value={m.provider} onChange={(e) => change(n, { provider: e.target.value as Model["provider"] })}><option value="ollama">Ollama</option><option value="openai">OpenAI format (llama.cpp, vLLM, …)</option></select>}</Field>
          <Field label="Model">{(id) => <input id={id} className="input font-mono" value={m.model} onChange={(e) => change(n, { model: e.target.value })} />}</Field>
          <Field label="Address" hint="Empty: the AI service of this server">{(id) => <input id={id} className="input font-mono" value={m.url} onChange={(e) => change(n, { url: e.target.value })} />}</Field>
          {m.provider === "openai" && <Field label="Key" hint={m.has_key ? "A key is stored. Empty keeps it." : "Only if the service asks for one"}>{(id) => <input id={id} type="password" autoComplete="off" className="input" value={m.key ?? ""} onChange={(e) => change(n, { key: e.target.value })} />}</Field>}
        </div>
        <div className="flex flex-wrap items-center gap-4"><label className="flex gap-2"><input type="checkbox" checked={m.external} onChange={(e) => change(n, { external: e.target.checked })} />Outside our network</label><label className="flex gap-2"><input type="checkbox" checked={m.think} onChange={(e) => change(n, { think: e.target.checked })} />Think longer (slower)</label>
          <Button kind="quiet" disabled={busy || !m.model} onClick={() => void test(n)}>Test</Button>{n > 0 && <Button kind="quiet" onClick={() => { const l = [...list]; [l[n - 1], l[n]] = [l[n], l[n - 1]]; setTests({}); setEdit(l); }}>Move up</Button>}{list.length > 1 && <Button kind="quiet" onClick={() => { setTests({}); setEdit(list.filter((_, i) => i !== n)); }}>Remove</Button>}</div>
      </li>; })}</ol>
      {a.fast !== undefined && <div className="border-t border-line pt-3"><Field label="Model for conversation" hint="A small, fast model of this server that talks and sorts messages. The models above do the planning and answer questions. off: no model of its own">{(id) => <input id={id} className="input font-mono" value={fast ?? a.fast} onChange={(e) => { setDone(""); setFast(e.target.value); }} />}</Field></div>}
      <p className="text-[13px] text-muted">Search by meaning: {a.state.embedding.model || "off"}{a.state.embedding.model && (a.state.embedding.installed ? ", installed" : ", not installed; the search uses words only")}</p>
      <ErrorNote error={error} />{done && <Note tone="ok">{done}</Note>}
      <div className="flex flex-wrap gap-2"><Button kind="main" disabled={busy || (!edit && fast === null) || list.some((m) => !m.model.trim())} onClick={() => void save()}>Save the models</Button>{list.length < 6 && <Button disabled={busy} onClick={() => setEdit([...list, { provider: "ollama", url: "", model: "", think: false, external: false }])}>Add a model</Button>}
        <Button disabled={busy} onClick={() => void work(async () => { await api("/system/ai/install", { method: "POST" }); setDone("The server loads the models now. This can take an hour; the state is shown under Server version."); await qc.invalidateQueries({ queryKey: ["server-update"] }); })}>Install missing models</Button></div>
    </section>
  );
}
