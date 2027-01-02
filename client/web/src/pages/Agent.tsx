import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, when } from "../api";
import { useApp } from "../ctx";
import { Button, ErrorNote, Loading, Note, Page } from "../ui";

type Step = { text: string; state: "running" | "done" | "failed"; detail: string };
type Task = { id: number; group_id: number | null; group: string; instruction: string; status: "pending" | "running" | "completed" | "partial" | "failed" | "cancelled" | "answered"; kind: string; steps: Step[]; answer: string; created_at: string; finished_at: string | null; plan?: { tool: string; by: string; state: string }[]; result: { sources?: string[]; choices?: string[]; waiting?: boolean; ai?: { model: string; seconds: number; tokens_out?: number; error?: string }[]; seconds?: number } };
/** One message and its answer. Only if it asked for work there is a task. id null: a task that was given without a message (a file, an older program). */
type Item = { id: number | null; text: string; status: "answering" | "answered" | "failed" | "cancelled" | "task"; kind: string; answer: string; created_at: string; finished_at: string | null; task: Task | null;
  result: { sources?: string[]; choices?: string[]; ai?: { model: string; seconds: number }[]; queue?: number; model?: number; first?: number; seconds?: number } };
/** What the server has written so far for something that is not finished. */
type Live = { id: number; text: string; steps?: Step[]; kind: string };
const STATUS = { pending: "Pending", running: "Running", completed: "Completed", partial: "Partly completed", failed: "Failed", cancelled: "Stopped", answered: "" };
/** Talk and answers are no work, so no state is shown for them. */
const state = (t: Task) => (t.result.waiting && t.status === "partial" ? "Needs your answer" : t.status === "failed" && (t.kind === "chat" || t.kind === "question") ? "No answer" : STATUS[t.status] ?? "");
const zone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; } };
const AUDIO = /\.(wav|mp3|m4a|ogg|oga|opus|webm|flac|aac)$/i;
const EXAMPLES = ["Create a group called Core, code C01, location Lahore", "Add MikroTik router Core-R1 at 10.0.0.1 and put it into group Core", "Collect and organize all information about my network", "What is wrong with my network, and what should I check first?", "Remember that I prefer short reports", "Remind me tomorrow at 9 am to check the backup"];
/** "Not Found" in this wording comes from a server that does not know the address at all. */
const missing = (e: unknown) => e instanceof ApiError && e.status === 404 && e.message === "Not Found";
const open = (t?: Task | null) => t?.status === "pending" || t?.status === "running";
const busy = (x: Item) => x.status === "answering" || open(x.task);
const alone = (t: Task): Item => ({ id: null, text: t.instruction, status: "task", kind: "task", answer: "", result: {}, created_at: t.created_at, finished_at: t.finished_at, task: t });
/** A server older than 1.8.0 knows only tasks. */
const older = (e: unknown) => missing(e) || (e instanceof ApiError && e.status === 405);
/** The server writes times as [[2026-12-27T18:00:00+00:00]]. Passwords are shown as a word, not as a number of the server. */
const readable = (s: string) => s.replace(/\[\[([^\]]+)\]\]/g, (_, t) => when(t)).replace(/\[removed(?:-\d+)?\]/g, "••••••");
/** A server older than 1.5.0 refuses the two extra fields and then has stored nothing, so it is asked again without them. */
const instruct = (body: { text: string; group_id?: number | null; document_id?: number }, spoken = false) => api<Task>("/agent/tasks", { body: { ...body, timezone: zone(), spoken } })
  .catch((e) => { if (e instanceof ApiError && e.status === 422 && body.text.length > 1) return api<Task>("/agent/tasks", { body }); throw e; });
let draft = ""; // survives a visit to another page, and is gone when the program closes, because it may contain a password

function Work({ t: stored, live, last, reply }: { t: Task; live?: Live; last: boolean; reply: (s: string) => void }) {
  const t = live && open(stored) ? { ...stored, status: "running" as const, steps: live.steps?.length ? live.steps : stored.steps, kind: live.kind || stored.kind, answer: live.text } : stored;
  const qc = useQueryClient(), stop = () => void api(`/agent/tasks/${t.id}/cancel`, { method: "POST" }).catch(() => undefined).then(() => qc.invalidateQueries({ queryKey: ["agent"] }));
  const on = open(t);
  return (
    <div className="panel flex flex-col gap-3 p-4" aria-busy={on}>
      <p className="flex flex-wrap items-baseline justify-between gap-3 text-[13px] text-muted"><span>{state(t) && <b className={t.status === "failed" ? "text-down" : "text-ink"}>{state(t)}{t.group && ", "}</b>}{t.group}</span><span className="flex items-baseline gap-3">{on && <button type="button" className="underline" onClick={stop}>Stop</button>}{when(t.finished_at ?? t.created_at)}</span></p>
      {t.status === "pending" && <p role="status">This begins when your work before it is done. You can go on writing.</p>}
      {t.steps.length > 0 && <details open={on} key={String(on)}><summary className="text-[13px] text-muted">{on ? "Progress" : t.steps.length === 1 ? "1 step" : `${t.steps.length} steps`}</summary>
        <ol className="mt-1.5 flex flex-col gap-1 text-[14px]">{t.steps.map((s, n) => <li key={n} className="flex gap-2"><span aria-hidden="true" className={`w-4 text-center ${s.state === "failed" ? "text-down" : s.state === "done" ? "text-live" : ""}`}>{s.state === "running" ? "…" : s.state === "failed" ? "✕" : "✓"}</span><span className={s.state === "running" ? "font-medium" : ""}>{s.text}{s.detail && <span className="text-muted">: {s.detail}</span>}</span></li>)}</ol></details>}
      {t.answer && <div className="leading-relaxed break-words whitespace-pre-line" aria-live="off">{readable(t.answer)}</div>}
      {last && !on && <Choices list={t.result.choices} reply={reply} />}
      {!!t.result.sources?.length && <p className="text-[13px] text-muted">Source: {t.result.sources.join(", ")}{t.plan?.some((p) => p.by === "model") && ". The AI model planned this; the server checked and carried it out"}{!!t.result.ai?.length && ` (${(t.result.seconds ?? t.result.ai.reduce((n, a) => n + a.seconds, 0)).toFixed(1)} s)`}</p>}
    </div>
  );
}
const Choices = ({ list, reply }: { list?: string[]; reply: (s: string) => void }) => (list?.length ? <div className="flex flex-wrap gap-2" aria-label="Answers">{list.map((c) => <Button key={c} onClick={() => reply(c)}>{c}</Button>)}</div> : null);

/** A reply in the conversation: words, no card, no state. */
function Reply({ x, text, last, reply }: { x: Item; text: string; last: boolean; reply: (s: string) => void }) {
  const qc = useQueryClient(), on = x.status === "answering", words = on ? text : x.answer, s = x.result, seconds = s.seconds ?? s.ai?.reduce((n, a) => n + a.seconds, 0);
  const stop = () => void api(`/agent/messages/${x.id}/cancel`, { method: "POST" }).catch(() => undefined).then(() => qc.invalidateQueries({ queryKey: ["agent"] }));
  return (
    <div className="flex max-w-[85%] flex-col gap-2" aria-busy={on} data-reply>
      {words ? <div className={`leading-relaxed break-words whitespace-pre-line ${x.status === "failed" ? "text-down" : ""}`} aria-live="off">{readable(words)}</div> : on && <p role="status" aria-label="Writing an answer" className="animate-pulse text-muted motion-reduce:animate-none">•••</p>}
      {last && !on && <Choices list={s.choices} reply={reply} />}
      {on ? x.id !== null && x.id > 0 && <p className="text-[13px] text-muted"><button type="button" className="underline" onClick={stop}>Stop</button></p>
        : <p className="text-[13px] text-muted">{[when(x.finished_at ?? x.created_at), s.sources?.length ? `Source: ${s.sources.join(", ")}` : "", seconds !== undefined && s.ai?.length ? `${seconds.toFixed(1)} s${(s.queue ?? 0) >= 0.5 ? `, of these ${s.queue!.toFixed(1)} s waiting` : ""}` : ""].filter(Boolean).join(" · ")}</p>}
    </div>
  );
}

function Turn({ x, live, writing, last, reply }: { x: Item; live?: Live; writing?: Live; last: boolean; reply: (s: string) => void }) {
  const talk = x.task?.kind === "chat" && !open(x.task) ? { ...x, status: x.task.status === "failed" ? "failed" as const : "answered" as const, answer: x.task.answer, result: x.task.result, finished_at: x.task.finished_at } : x;
  return (
    <li className="flex flex-col gap-3">
      <div className="ml-auto max-w-[80%] rounded-lg bg-sunken px-4 py-2.5 break-words whitespace-pre-line">{readable(x.text)}</div>
      {talk.task && talk === x ? <Work t={talk.task} live={live?.id === talk.task.id ? live : undefined} last={last} reply={reply} /> : <Reply x={talk} text={writing && writing.id === x.id ? writing.text : ""} last={last} reply={reply} />}
    </li>
  );
}

/** Follows an address that answers as soon as there is more, until it says that it is done. */
function useLive<T>(path: string | undefined, show: (x: Omit<Live, "id">) => void, end: (x: T) => void) {
  const f = useRef({ show, end }); useEffect(() => { f.current = { show, end }; });
  useEffect(() => { // the list itself is still loaded every second, which is enough for a server without this address
    if (!path) return;
    let on = true;
    void (async () => {
      let after = -1;
      while (on) {
        const x = await api<{ done: boolean; n: number; text: string | null; steps?: Step[] | null; kind?: string } & T>(`${path}?after=${after}`).catch(() => null);
        if (!on || !x) return;
        if (x.done) return f.current.end(x);
        after = x.n;
        if (x.text !== null) f.current.show({ text: x.text, steps: x.steps ?? undefined, kind: x.kind ?? "" });
        await new Promise((r) => setTimeout(r, 60)); // many small requests a second would meet the limit of the server
      }
    })();
    return () => { on = false; };
  }, [path]);
}

/** One place for everything: instructions, information to store, questions. The work is done on the server and goes on if this page is closed. */
export function Agent() {
  const { group, groups, setGroup } = useApp(), qc = useQueryClient(), gid = group?.id ?? null;
  const [text, setText] = useState(draft), [error, setError] = useState<unknown>(), [sending, setSending] = useState(false), [hint, setHint] = useState(""), [rec, setRec] = useState(false);
  const end = useRef<HTMLFormElement>(null), file = useRef<HTMLInputElement>(null), box = useRef<HTMLTextAreaElement>(null), recorder = useRef<MediaRecorder | null>(null), running = useRef(new Set<number>()), spoken = useRef(false);
  const where = gid ? `?group_id=${gid}` : "";
  const q = useQuery({ queryKey: ["agent", gid], queryFn: () => api<Item[]>(`/agent/messages${where}`).catch((e) => { if (older(e)) return api<Task[]>(`/agent/tasks${where}`).then((l) => l.map(alone)); throw e; }), refetchInterval: (x) => (x.state.data?.some(busy) ? 1000 : 20_000) });
  const [sent, setSent] = useState<Item[]>([]), line = useRef<Promise<void>>(Promise.resolve()), count = useRef(0); // what was sent and has no number of the server yet
  const list = [...[...(q.data ?? [])].reverse(), ...sent], last = list.at(-1);
  const [live, setLive] = useState<Live>(), [writing, setWriting] = useState<Live>();
  const task = list.find((x) => open(x.task))?.task?.id, message = list.find((x) => x.status === "answering" && x.id !== null && x.id > 0)?.id;
  const put = (f: (x: Item) => Item) => qc.setQueriesData<Item[]>({ queryKey: ["agent"] }, (l) => l?.map(f));
  useLive<{ task: Task }>(task ? `/agent/live/${task}` : undefined, (x) => setLive({ ...x, id: task! }), ({ task: t }) => put((x) => (x.task?.id === t.id ? { ...x, task: t } : x)));
  useLive<{ message: Item }>(message ? `/agent/messages/${message}/live` : undefined, (x) => setWriting({ ...x, id: message! }), ({ message: m }) => { put((x) => (x.id === m.id ? m : x)); if (m.task) void place(m.task); });
  useEffect(() => { draft = text; }, [text]);
  useEffect(() => { // to the very end, so that the input, which stays at the bottom, covers nothing. The desktop program scrolls its main area, a browser the page
    const frame = requestAnimationFrame(() => { const m = end.current?.closest("main"); if (m && m.scrollHeight > m.clientHeight) m.scrollTop = m.scrollHeight; else window.scrollTo(0, document.body.scrollHeight); });
    return () => cancelAnimationFrame(frame);
  }, [last?.id, last?.status, last?.task?.status, last?.task?.steps.length, last?.answer, live?.text, writing?.text]);
  useEffect(() => () => { if (recorder.current?.state === "recording") recorder.current.stop(); }, []);
  useEffect(() => { // a finished task has changed records: every other page loads them again
    const now = new Set((q.data ?? []).filter((x) => open(x.task)).map((x) => x.task!.id));
    if ([...running.current].some((id) => !now.has(id))) void qc.invalidateQueries({ predicate: (x) => x.queryKey[0] === "g" || x.queryKey[0] === "groups" || x.queryKey[0] === "alert-feed" });
    running.current = now;
  }, [q.data, qc]);

  const sys = useQuery({ queryKey: ["sys"], queryFn: () => api<{ ai: { running: boolean; installed: boolean; model: string } }>("/system/status"), refetchInterval: 60_000 }), ai = sys.data?.ai;
  /** The work may have created or chosen another network. */
  const place = async (t: Task) => {
    if (t.group_id !== null && !groups.some((g) => g.id === t.group_id)) await qc.invalidateQueries({ queryKey: ["groups"] });
    if (t.group_id !== null && t.group_id !== gid) setGroup(t.group_id);
    void qc.invalidateQueries({ queryKey: ["agent"] });
  };
  const added = async (x: Item) => {
    qc.setQueryData<Item[]>(["agent", x.task?.group_id ?? gid], (l) => [x, ...(l ?? []).filter((y) => (x.id === null ? y.task?.id !== x.task?.id : y.id !== x.id))]);
    if (x.task) await place(x.task); else void qc.invalidateQueries({ queryKey: ["agent"] });
  };
  const run = async (f: () => Promise<void>) => { setSending(true); setError(undefined); setHint(""); try { await f(); } catch (e) { setError(e); } finally { setSending(false); box.current?.focus(); } };
  /** The words stand in the conversation at once, and the input is free for the next ones. They go to the server one after the other, so that their order stays. */
  const give = (words: string) => {
    const by = spoken.current, mark = -++count.current; spoken.current = false;
    setError(undefined); setHint("");
    setSent((l) => [...l, { id: mark, text: words, status: "answering", kind: "", answer: "", result: {}, created_at: new Date().toISOString(), finished_at: null, task: null }]);
    if (words === text.trim()) { draft = ""; setText(""); }
    line.current = line.current.then(async () => {
      try {
        const body = { text: words, group_id: gid };
        await added(await api<Item>("/agent/messages", { body: { ...body, timezone: zone(), spoken: by } }).catch((e) => { if (older(e)) return instruct(body, by).then(alone); throw e; }));
      } catch (e) { setError(e); setText((t) => t || words); } finally { setSent((l) => l.filter((x) => x.id !== mark)); box.current?.focus(); }
    });
  };
  const send = () => { if (text.trim().length >= 2 && !sending) give(text.trim()); };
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
    await added(alone(await instruct({ text: text.trim(), document_id: d.id }))); setText("");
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
    <Page title="Agent" intro="Talk with the agent, ask it, or give it work. It reads your devices without changing them, and keeps watching them.">
      {missing(q.error) ? <Note tone="error">This server runs an older version without the agent. It has to be upgraded to 1.5.0 or newer: sudo bash scripts/upgrade.sh</Note> : <ErrorNote error={q.error} />}
      {ai && !(ai.running && ai.installed) && <Note tone="warn">{ai.running ? `The AI model ${ai.model} is not installed on the server` : "The AI service on the server is not running"}, so I cannot talk with you or understand free wording. Clear instructions still work. {ai.running ? "An administrator can install it under Settings, AI models, or on the server with: sudo uplinko-agent models" : "On the server, sudo uplinko-agent status shows what is wrong."}</Note>}
      {q.isPending ? <Loading /> : !list.length ? (
        <section className="panel p-4" aria-label="Examples"><h2>What you can write</h2><ul className="mt-2 flex flex-col items-start gap-1.5">{EXAMPLES.map((x) => <li key={x}><button className="rounded-md px-2 py-1 text-left hover:bg-sunken" onClick={() => { setText(x); box.current?.focus(); }}>{x}</button></li>)}</ul></section>
      ) : <ol className="flex flex-col gap-6" aria-label="Conversation">{list.map((x) => <Turn key={x.id ?? `t${x.task?.id}`} x={x} live={live} writing={writing} last={x === last} reply={give} />)}</ol>}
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
