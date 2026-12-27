import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, emptyDraft, type Draft, type Issue } from "../api";
import { useApp } from "../ctx";
import { DraftEditor } from "../DraftEditor";
import { Button, ErrorNote, Field, Note, Page } from "../ui";

type Transcript = { session_id: number; text: string; language: string; probability: number };

export function Voice() {
  const gid = useApp().group!.id, nav = useNavigate();
  const sys = useQuery({ queryKey: ["sys"], queryFn: () => api<{ voice_language: string }>("/system/status") });
  const [picked, setLang] = useState<string | null>(null), lang = picked ?? sys.data?.voice_language ?? "ur";
  const [text, setText] = useState(""), [session, setSession] = useState<Transcript | null>(null);
  const [result, setResult] = useState<{ draft: Draft; issues: Issue[]; n: number } | null>(null), [rec, setRec] = useState(false), [secs, setSecs] = useState(0), [micError, setMicError] = useState("");
  const recorder = useRef<MediaRecorder | null>(null), file = useRef<HTMLInputElement>(null);
  const q = session ? `&session_id=${session.session_id}` : "";

  const transcribe = useMutation({
    mutationFn: (audio: Blob) => { const f = new FormData(); f.append("file", audio, (audio as File).name || "recording.webm"); f.append("language", lang); return api<Transcript>(`/voice/transcribe?group_id=${gid}`, { form: f }); },
    onSuccess: (r) => { setSession(r); setText(r.text); setResult(null); },
  });
  const extract = useMutation({
    mutationFn: () => api<{ draft: Draft; issues: Issue[] }>(`/voice/extract?group_id=${gid}${q}`, { body: { text } }),
    onSuccess: (r) => setResult({ draft: { ...emptyDraft(), ...r.draft }, issues: r.issues, n: Date.now() }),
  });

  useEffect(() => { if (!rec) return; setSecs(0); const t = setInterval(() => setSecs((s) => s + 1), 1000); return () => clearInterval(t); }, [rec]);
  useEffect(() => () => { if (recorder.current?.state === "recording") recorder.current.stop(); }, []);

  const toggle = async () => {
    if (rec) return recorder.current?.stop();
    setMicError("");
    if (!navigator.mediaDevices?.getUserMedia) return setMicError("This browser only allows the microphone on an HTTPS page. You can upload a recording instead.");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true }), chunks: Blob[] = [], r = new MediaRecorder(stream);
      r.ondataavailable = (e) => chunks.push(e.data);
      r.onstop = () => { stream.getTracks().forEach((t) => t.stop()); setRec(false); transcribe.mutate(new Blob(chunks, { type: r.mimeType })); };
      recorder.current = r; r.start(); setRec(true);
    } catch { setMicError("The microphone could not be used. Allow it in the browser, or upload a recording."); }
  };

  return (
    <Page title="Teach by voice" intro="Explain one client's primary and backup path in your own words. You check everything before it is saved.">
      <section className="panel flex flex-col gap-4 p-4">
        <div className="flex flex-wrap items-end gap-3">
          <div className="w-44"><Field label="Spoken language">{(id) => <select id={id} className="input" value={lang} onChange={(e) => setLang(e.target.value)}><option value="ur">Urdu</option><option value="en">English</option><option value="hi">Hindi</option><option value="">Detect</option></select>}</Field></div>
          <Button kind={rec ? "danger" : "main"} disabled={transcribe.isPending} onClick={toggle}>{rec ? `Stop recording (${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")})` : "Record"}</Button>
          <Button disabled={rec || transcribe.isPending} onClick={() => file.current?.click()}>Upload a recording</Button>
          <input ref={file} type="file" hidden accept="audio/*,video/webm" aria-label="Recording" onChange={(e) => { const f = e.target.files?.[0]; if (f) transcribe.mutate(f); e.target.value = ""; }} />
          {transcribe.isPending && <span role="status" className="text-muted">Turning speech into text. This can take a minute.</span>}
        </div>
        {micError && <Note tone="warn">{micError}</Note>}<ErrorNote error={transcribe.error} />
        <Field label="What was said" hint={session ? `Detected language ${session.language}, ${Math.round(session.probability * 100)}% sure. Correct any names or numbers before you continue.` : "You can also type or paste the description here."}>
          {(id) => <textarea id={id} dir="auto" rows={5} className="input text-[16px] leading-relaxed" value={text} onChange={(e) => setText(e.target.value)} placeholder="Azam Fiber ki primary MikroTik One ether1 se Cisco Switch One tak jati hai, VLAN 100. Backup MikroTik Two se Cisco Switch Two tak, VLAN 200." />}</Field>
        <div className="flex flex-wrap items-center gap-3">
          <Button kind={text && !result ? "main" : "plain"} disabled={text.trim().length < 3 || extract.isPending} onClick={() => extract.mutate()}>Read the path from this text</Button>
          {extract.isPending && <span role="status" className="text-muted">The AI model is reading it. On a CPU this can take a minute or two.</span>}
        </div>
        <ErrorNote error={extract.error} />
        {extract.error && !result && <Button className="self-start" onClick={() => setResult({ draft: emptyDraft(), issues: [], n: Date.now() })}>Fill the form by hand</Button>}
      </section>
      {result && <section className="flex flex-col gap-3"><h2>Check before saving</h2><DraftEditor key={result.n} initial={result.draft} initialIssues={result.issues.length ? result.issues : undefined} voiceSession={session?.session_id} onSaved={(id) => nav(`/clients/${id}`)} /></section>}
    </Page>
  );
}
