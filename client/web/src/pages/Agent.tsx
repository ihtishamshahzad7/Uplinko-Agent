import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, when } from "../api";
import { useApp } from "../ctx";
import { Button, ErrorNote, Loading, Note, Page } from "../ui";

type Step = { text: string; state: "running" | "done" | "failed"; detail: string };
type Task = { id: number; group_id: number; group: string; instruction: string; status: "pending" | "running" | "completed" | "partial" | "failed"; kind: string; steps: Step[]; answer: string; created_at: string; finished_at: string | null; result: { sources?: string[] } };
const STATUS = { pending: "Pending", running: "Running", completed: "Completed", partial: "Partly completed", failed: "Failed" };
const EXAMPLES = ["Collect and organize all information about my network", "What information is missing from this network?", "Which devices are down?", "Add MikroTik router Core-R1 at 10.0.0.1", "Remember that the spare router is in rack B4"];
const open = (t: Task) => t.status === "pending" || t.status === "running";
/** The server writes times as [[2026-12-27T18:00:00+00:00]]. Passwords are shown as a word, not as a number of the server. */
const readable = (s: string) => s.replace(/\[\[([^\]]+)\]\]/g, (_, t) => when(t)).replace(/\[removed(?:-\d+)?\]/g, "••••••");
let draft = ""; // survives a visit to another page, and is gone when the program closes, because it may contain a password

function Turn({ t }: { t: Task }) {
  const busy = open(t);
  return (
    <li className="flex flex-col gap-3">
      <div className="ml-auto max-w-[80%] rounded-lg bg-sunken px-4 py-2.5 break-words whitespace-pre-line">{readable(t.instruction)}</div>
      <div className="panel flex flex-col gap-3 p-4" aria-busy={busy}>
        <p className="flex flex-wrap items-baseline justify-between gap-3 text-[13px] text-muted"><span><b className={t.status === "failed" ? "text-down" : "text-ink"}>{STATUS[t.status]}</b>, {t.group}</span><span>{when(t.finished_at ?? t.created_at)}</span></p>
        {t.status === "pending" && <p role="status">Waiting for the server to take it up…</p>}
        {t.steps.length > 0 && <details open={busy} key={String(busy)}><summary className="text-[13px] text-muted">{busy ? "Progress" : `${t.steps.length} steps`}</summary>
          <ol className="mt-1.5 flex flex-col gap-1 text-[14px]">{t.steps.map((s, n) => <li key={n} className="flex gap-2"><span aria-hidden="true" className={`w-4 text-center ${s.state === "failed" ? "text-down" : s.state === "done" ? "text-live" : ""}`}>{s.state === "running" ? "…" : s.state === "failed" ? "✕" : "✓"}</span><span className={s.state === "running" ? "font-medium" : ""}>{s.text}{s.detail && <span className="text-muted">: {s.detail}</span>}</span></li>)}</ol></details>}
        {t.answer && <div className="leading-relaxed break-words whitespace-pre-line">{readable(t.answer)}</div>}
        {!!t.result.sources?.length && <p className="text-[13px] text-muted">Source: {t.result.sources.join(", ")}</p>}
      </div>
    </li>
  );
}

/** One place for everything: instructions, information to store, questions. The work is done on the server and goes on if this page is closed. */
export function Agent() {
  const { group, groups, setGroup } = useApp(), qc = useQueryClient(), gid = group?.id ?? null;
  const [text, setText] = useState(draft), [error, setError] = useState<unknown>(), [sending, setSending] = useState(false), [hint, setHint] = useState(""), [rec, setRec] = useState(false);
  const end = useRef<HTMLFormElement>(null), file = useRef<HTMLInputElement>(null), box = useRef<HTMLTextAreaElement>(null), recorder = useRef<MediaRecorder | null>(null), running = useRef(new Set<number>());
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

  const added = async (t: Task) => {
    if (!groups.some((g) => g.id === t.group_id)) await qc.invalidateQueries({ queryKey: ["groups"] });
    if (t.group_id !== gid) setGroup(t.group_id);
    qc.setQueryData<Task[]>(["agent", t.group_id], (l) => [t, ...(l ?? []).filter((x) => x.id !== t.id)]);
    void qc.invalidateQueries({ queryKey: ["agent"] });
  };
  const run = async (f: () => Promise<void>) => { setSending(true); setError(undefined); setHint(""); try { await f(); } catch (e) { setError(e); } finally { setSending(false); box.current?.focus(); } };
  const send = () => { if (text.trim().length < 2 || sending) return; void run(async () => { const t = await api<Task>("/agent/tasks", { body: { text: text.trim(), group_id: gid } }); setText(""); await added(t); }); };
  const attach = (f: File) => void run(async () => {
    const form = new FormData(); form.append("file", f);
    const d = await api<{ id: number; warning?: string }>(`/documents?group_id=${gid}`, { form });
    if (d.warning) setHint(d.warning);
    await added(await api<Task>("/agent/tasks", { body: { text: text.trim(), document_id: d.id } })); setText("");
  });
  const speak = async () => {
    if (rec) return recorder.current?.stop();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true }), parts: Blob[] = [], r = new MediaRecorder(stream);
      r.ondataavailable = (e) => parts.push(e.data);
      r.onstop = () => { stream.getTracks().forEach((t) => t.stop()); setRec(false); void run(async () => {
        const form = new FormData(); form.append("file", new Blob(parts, { type: r.mimeType }), "recording.webm");
        const a = await api<{ text: string; warning?: string }>(`/voice/transcribe?group_id=${gid}`, { form });
        setText((t) => `${t} ${a.text}`.trim()); setHint(a.warning ?? "Check names and numbers, then press Send.");
      }); };
      recorder.current = r; r.start(); setRec(true);
    } catch { setError(new Error("The microphone could not be used. Allow it, or type the instruction.")); }
  };

  return (
    <Page title="Agent" intro="Give an instruction, information to store, or a question. The agent stores it on the server, reads your devices without changing them, and keeps watching them.">
      <ErrorNote error={q.error} />
      {q.isPending ? <Loading /> : !list.length ? (
        <section className="panel p-4" aria-label="Examples"><h2>What you can write</h2><ul className="mt-2 flex flex-col items-start gap-1.5">{EXAMPLES.map((x) => <li key={x}><button className="rounded-md px-2 py-1 text-left hover:bg-sunken" onClick={() => { setText(x); box.current?.focus(); }}>{x}</button></li>)}</ul></section>
      ) : <ol className="flex flex-col gap-6" aria-label="Instructions">{list.map((t) => <Turn key={t.id} t={t} />)}</ol>}
      <form ref={end} className="sticky bottom-0 -mb-5 flex flex-col gap-2 border-t border-line bg-ground pt-3 pb-5" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <ErrorNote error={error} />{hint && <Note tone="warn">{hint}</Note>}
        <textarea ref={box} aria-label="Instruction" dir="auto" rows={Math.min(8, Math.max(2, text.split("\n").length))} className="input leading-relaxed" value={text} maxLength={50000} autoFocus placeholder="Write an instruction, information or a question. Enter sends, Shift+Enter starts a new line."
          onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
        <div className="flex flex-wrap items-center gap-2">
          <Button kind="main" type="submit" disabled={sending || text.trim().length < 2}>{sending ? "Sending…" : "Send"}</Button>
          {gid && <><Button disabled={sending} onClick={() => file.current?.click()}>Attach a file</Button><Button kind={rec ? "danger" : "plain"} disabled={sending} onClick={() => void speak()}>{rec ? "Stop recording" : "Speak"}</Button>
            <input ref={file} type="file" hidden aria-label="File for the agent" onChange={(e) => { const f = e.target.files?.[0]; if (f) attach(f); e.target.value = ""; }} /></>}
          <span className="text-[13px] text-muted">You may write device logins here. They are encrypted on the server and never shown in the chat.</span>
        </div>
      </form>
    </Page>
  );
}
