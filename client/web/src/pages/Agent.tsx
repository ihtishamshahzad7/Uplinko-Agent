import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, when } from "../api";
import { useApp } from "../ctx";
import { Button, ErrorNote, Loading, Note, Page } from "../ui";

type Step = { text: string; state: "running" | "done" | "failed"; detail: string };
type Task = { id: number; group_id: number | null; group: string; instruction: string; status: "pending" | "running" | "completed" | "partial" | "failed" | "cancelled" | "answered"; kind: string; steps: Step[]; answer: string; created_at: string; finished_at: string | null; plan?: { tool: string; by: string; state: string }[]; result: { sources?: string[]; choices?: string[]; waiting?: boolean; ai?: { model: string; seconds: number; tokens_out?: number; error?: string }[] } };
const STATUS = { pending: "Pending", running: "Running", completed: "Completed", partial: "Partly completed", failed: "Failed", cancelled: "Stopped", answered: "" };
/** Talk and answers are no work, so no state is shown for them. */
const state = (t: Task) => (t.result.waiting && t.status === "partial" ? "Needs your answer" : t.status === "failed" && (t.kind === "chat" || t.kind === "question") ? "No answer" : STATUS[t.status] ?? "");
const zone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; } };
const AUDIO = /\.(wav|mp3|m4a|ogg|oga|opus|webm|flac|aac)$/i;
const EXAMPLES = ["Create a group called Core, code C01, location Lahore", "Add MikroTik router Core-R1 at 10.0.0.1 and put it into group Core", "Collect and organize all information about my network", "What is wrong with my network, and what should I check first?", "Remember that I prefer short reports", "Remind me tomorrow at 9 am to check the backup"];
/** "Not Found" in this wording comes from a server that does not know the address at all. */
const missing = (e: unknown) => e instanceof ApiError && e.status === 404 && e.message === "Not Found";
const open = (t: Task) => t.status === "pending" || t.status === "running";
/** The server writes times as [[2026-12-27T18:00:00+00:00]]. Passwords are shown as a word, not as a number of the server. */
const readable = (s: string) => s.replace(/\[\[([^\]]+)\]\]/g, (_, t) => when(t)).replace(/\[removed(?:-\d+)?\]/g, "••••••");
/** A server older than 1.5.0 refuses the two extra fields and then has stored nothing, so it is asked again without them. */
const instruct = (body: { text: string; group_id?: number | null; document_id?: number }, spoken = false) => api<Task>("/agent/tasks", { body: { ...body, timezone: zone(), spoken } })
  .catch((e) => { if (e instanceof ApiError && e.status === 422 && body.text.length > 1) return api<Task>("/agent/tasks", { body }); throw e; });
let draft = ""; // survives a visit to another page, and is gone when the program closes, because it may contain a password

function Turn({ t, last, reply }: { t: Task; last: boolean; reply: (s: string) => void }) {
  const qc = useQueryClient(), stop = () => void api(`/agent/tasks/${t.id}/cancel`, { method: "POST" }).catch(() => undefined).then(() => qc.invalidateQueries({ queryKey: ["agent"] }));
  const busy = open(t);
  return (
    <li className="flex flex-col gap-3">
      <div className="ml-auto max-w-[80%] rounded-lg bg-sunken px-4 py-2.5 break-words whitespace-pre-line">{readable(t.instruction)}</div>
      <div className="panel flex flex-col gap-3 p-4" aria-busy={busy}>
        <p className="flex flex-wrap items-baseline justify-between gap-3 text-[13px] text-muted"><span>{state(t) && <b className={t.status === "failed" ? "text-down" : "text-ink"}>{state(t)}{t.group && ", "}</b>}{t.group}</span><span className="flex items-baseline gap-3">{busy && <button type="button" className="underline" onClick={stop}>Stop</button>}{when(t.finished_at ?? t.created_at)}</span></p>
        {t.status === "pending" && <p role="status">One moment…</p>}
        {t.steps.length > 0 && (busy || t.kind !== "chat" || t.status === "failed") && <details open={busy} key={String(busy)}><summary className="text-[13px] text-muted">{busy ? "Progress" : t.steps.length === 1 ? "1 step" : `${t.steps.length} steps`}</summary>
          <ol className="mt-1.5 flex flex-col gap-1 text-[14px]">{t.steps.map((s, n) => <li key={n} className="flex gap-2"><span aria-hidden="true" className={`w-4 text-center ${s.state === "failed" ? "text-down" : s.state === "done" ? "text-live" : ""}`}>{s.state === "running" ? "…" : s.state === "failed" ? "✕" : "✓"}</span><span className={s.state === "running" ? "font-medium" : ""}>{s.text}{s.detail && <span className="text-muted">: {s.detail}</span>}</span></li>)}</ol></details>}
        {t.answer && <div className="leading-relaxed break-words whitespace-pre-line">{readable(t.answer)}</div>}
        {last && !busy && !!t.result.choices?.length && <div className="flex flex-wrap gap-2" aria-label="Answers">{t.result.choices.map((c) => <Button key={c} onClick={() => reply(c)}>{c}</Button>)}</div>}
        {!!t.result.sources?.length && <p className="text-[13px] text-muted">Source: {t.result.sources.join(", ")}{t.plan?.some((p) => p.by === "model") && ". The AI model planned this; the server checked and carried it out"}{!!t.result.ai?.length && ` (${Math.round(t.result.ai.reduce((n, a) => n + a.seconds, 0))} s)`}</p>}
      </div>
    </li>
  );
}

/** One place for everything: instructions, information to store, questions. The work is done on the server and goes on if this page is closed. */
export function Agent() {
  const { group, groups, setGroup } = useApp(), qc = useQueryClient(), gid = group?.id ?? null;
  const [text, setText] = useState(draft), [error, setError] = useState<unknown>(), [sending, setSending] = useState(false), [hint, setHint] = useState(""), [rec, setRec] = useState(false);
  const end = useRef<HTMLFormElement>(null), file = useRef<HTMLInputElement>(null), box = useRef<HTMLTextAreaElement>(null), recorder = useRef<MediaRecorder | null>(null), running = useRef(new Set<number>()), spoken = useRef(false);
  const q = useQuery({ queryKey: ["agent", gid], queryFn: () => api<Task[]>(`/agent/tasks${gid ? `?group_id=${gid}` : ""}`), refetchInterval: (x) => (x.state.data?.some(open) ? 1000 : 20_000) });
  const list = [...(q.data ?? [])].reverse(), last = list.at(-1);
  useEffect(() => { draft = text; }, [text]);
  useEffect(() => { // to the very end, so that the input, which stays at the bottom, covers nothing. The desktop program scrolls its main area, a browser the page
    const frame = requestAnimationFrame(() => { const m = end.current?.closest("main"); if (m && m.scrollHeight > m.clientHeight) m.scrollTop = m.scrollHeight; else window.scrollTo(0, document.body.scrollHeight); });
    return () => cancelAnimationFrame(frame);
  }, [last?.id, last?.status, last?.steps.length, last?.answer]);
  useEffect(() => () => { if (recorder.current?.state === "recording") recorder.current.stop(); }, []);
  useEffect(() => { // a finished task has changed records: every other page loads them again
    const now = new Set((q.data ?? []).filter(open).map((t) => t.id));
    if ([...running.current].some((id) => !now.has(id))) void qc.invalidateQueries({ predicate: (x) => x.queryKey[0] === "g" || x.queryKey[0] === "groups" || x.queryKey[0] === "alert-feed" });
    running.current = now;
  }, [q.data, qc]);

  const sys = useQuery({ queryKey: ["sys"], queryFn: () => api<{ ai: { running: boolean; installed: boolean; model: string } }>("/system/status"), refetchInterval: 60_000 }), ai = sys.data?.ai;
  const added = async (t: Task) => {
    if (t.group_id !== null && !groups.some((g) => g.id === t.group_id)) await qc.invalidateQueries({ queryKey: ["groups"] });
    if (t.group_id !== null && t.group_id !== gid) setGroup(t.group_id);
    qc.setQueryData<Task[]>(["agent", t.group_id ?? gid], (l) => [t, ...(l ?? []).filter((x) => x.id !== t.id)]);
    void qc.invalidateQueries({ queryKey: ["agent"] });
  };
  const run = async (f: () => Promise<void>) => { setSending(true); setError(undefined); setHint(""); try { await f(); } catch (e) { setError(e); } finally { setSending(false); box.current?.focus(); } };
  const give = (words: string) => run(async () => { const t = await instruct({ text: words, group_id: gid }, spoken.current); spoken.current = false; if (words === text.trim()) { draft = ""; setText(""); } await added(t); });
  const send = () => { if (text.trim().length >= 2 && !sending) void give(text.trim()); };
  /** The words appear in the input, so that names and numbers can be checked. Sent, they take the same way as typed ones. */
  const hear = (sound: Blob, name: string) => run(async () => {
    const form = new FormData(); form.append("file", sound, name);
    const a = await api<{ text: string; warning?: string }>(`/voice/transcribe${gid ? `?group_id=${gid}` : ""}`, { form });
    spoken.current = true; setText((t) => `${t} ${a.text}`.trim()); setHint(a.warning ?? "Check names and numbers, then press Send.");
  });
  const attach = (f: File) => void (AUDIO.test(f.name) || f.type.startsWith("audio/") ? hear(f, f.name) : !gid ? run(async () => { throw new Error("Tell me about your network first, for example: Create a new network called Core Network. Then files can be stored in it."); }) : run(async () => {
    const form = new FormData(); form.append("file", f);
    const d = await api<{ id: number; warning?: string }>(`/documents?group_id=${gid}`, { form });
    if (d.warning) setHint(d.warning);
    await added(await instruct({ text: text.trim(), document_id: d.id })); setText("");
  }));
  const speak = async () => {
    if (rec) return recorder.current?.stop();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true }), parts: Blob[] = [], kind = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"].find((x) => MediaRecorder.isTypeSupported?.(x)), r = new MediaRecorder(stream, kind ? { mimeType: kind } : undefined);
      r.ondataavailable = (e) => { if (e.data.size) parts.push(e.data); };
      r.onstop = () => {
        stream.getTracks().forEach((t) => t.stop()); setRec(false);
        const end = /ogg/.test(r.mimeType) ? "ogg" : /mp4/.test(r.mimeType) ? "m4a" : "webm";
        if (parts.length) void hear(new Blob(parts, { type: r.mimeType }), `recording.${end}`); else setError(new Error("Nothing was recorded. Check the microphone in the Windows sound settings."));
      };
      recorder.current = r; r.start(); setRec(true);
    } catch { setError(new Error("The microphone could not be used. Allow it, or type the instruction.")); }
  };

  return (
    <Page title="Agent" intro="Give an instruction, information to store, or a question. The agent stores it on the server, reads your devices without changing them, and keeps watching them.">
      {missing(q.error) ? <Note tone="error">This server runs an older version without the agent. It has to be upgraded to 1.5.0 or newer: sudo bash scripts/upgrade.sh</Note> : <ErrorNote error={q.error} />}
      {ai && !(ai.running && ai.installed) && <Note tone="warn">{ai.running ? `The AI model ${ai.model} is not installed on the server` : "The AI service on the server is not running"}, so I cannot talk with you or understand free wording. Clear instructions still work. {ai.running ? "An administrator can install it under Settings, AI models, or on the server with: sudo uplinko-agent models" : "On the server, sudo uplinko-agent status shows what is wrong."}</Note>}
      {q.isPending ? <Loading /> : !list.length ? (
        <section className="panel p-4" aria-label="Examples"><h2>What you can write</h2><ul className="mt-2 flex flex-col items-start gap-1.5">{EXAMPLES.map((x) => <li key={x}><button className="rounded-md px-2 py-1 text-left hover:bg-sunken" onClick={() => { setText(x); box.current?.focus(); }}>{x}</button></li>)}</ul></section>
      ) : <ol className="flex flex-col gap-6" aria-label="Instructions">{list.map((t) => <Turn key={t.id} t={t} last={t === last} reply={(x) => void give(x)} />)}</ol>}
      <form ref={end} className="sticky bottom-0 -mb-5 flex flex-col gap-2 border-t border-line bg-ground pt-3 pb-5" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <ErrorNote error={error} />{hint && <Note tone="warn">{hint}</Note>}
        <textarea ref={box} aria-label="Instruction" dir="auto" rows={Math.min(8, Math.max(2, text.split("\n").length))} className="input leading-relaxed" value={text} maxLength={50000} autoFocus placeholder="Write an instruction, information or a question. Enter sends, Shift+Enter starts a new line."
          onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
        <div className="flex flex-wrap items-center gap-2">
          <Button kind="main" type="submit" disabled={sending || missing(q.error) || text.trim().length < 2}>{sending ? "Sending…" : "Send"}</Button>
          <Button disabled={sending} onClick={() => file.current?.click()}>Attach a file</Button><Button kind={rec ? "danger" : "plain"} disabled={sending} onClick={() => void speak()}>{rec ? "Stop recording" : "Speak"}</Button>
            <input ref={file} type="file" hidden aria-label="File for the agent" onChange={(e) => { const f = e.target.files?.[0]; if (f) attach(f); e.target.value = ""; }} />
          <span className="text-[13px] text-muted">You may write device logins here. They are encrypted on the server and never shown in the chat.</span>
        </div>
      </form>
    </Page>
  );
}
