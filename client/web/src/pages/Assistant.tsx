import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, when, type Topology } from "../api";
import { useApp, useGroupQuery } from "../ctx";
import { TopologyView } from "../Topology";
import { Button, ErrorNote, Note, Page } from "../ui";

type Answer = { answer: string; tools: { tool: string; ok: boolean }[]; topologies: Topology[]; ai: boolean; grounded?: boolean; extraction: unknown; conversation_id: number | null; save?: { ok: boolean; id?: number } };
type Saved = { id: number; title: string; updated_at: string };
type Turn = { q: string; a?: Answer };

export function Assistant() {
  const { group } = useApp(), [turns, setTurns] = useState<Turn[]>([]), [text, setText] = useState(""), end = useRef<HTMLDivElement>(null);
  const [chat, setChat] = useState<number | null>(null), qc = useQueryClient(), saved = useGroupQuery<Saved[]>("/conversations"), [error, setError] = useState<unknown>();
  const ask = useMutation({
    mutationFn: (q: string) => api<Answer>(`/assistant/ask?group_id=${group!.id}`, { body: { question: q, conversation_id: chat, history: turns.filter((t) => t.a).slice(-3).flatMap((t) => [{ role: "user", content: t.q }, { role: "assistant", content: t.a!.answer.slice(0, 2000) }]) } }),
    onSuccess: (a) => { setTurns((t) => [...t.slice(0, -1), { q: t.at(-1)!.q, a }]); if (a.conversation_id) setChat(a.conversation_id); if (a.save?.ok) qc.invalidateQueries({ queryKey: ["g", group!.id, "/notes"] }); qc.invalidateQueries({ queryKey: ["g", group!.id, "/conversations"] }); },
    onError: (_, q) => { setTurns((t) => t.slice(0, -1)); setText(q); },
  });
  useEffect(() => { end.current?.scrollIntoView?.({ block: "nearest" }); }, [turns, ask.isPending]);
  const openChat = async (id: number) => {
    try {
      const c = await api<{ messages: { role: string; content: string; tools: string[] }[] }>(`/conversations/${id}`), list: Turn[] = [];
      for (const m of c.messages) if (m.role === "user") list.push({ q: m.content }); else if (list.length) list.at(-1)!.a = { answer: m.content, tools: m.tools.map((tool) => ({ tool, ok: true })), topologies: [], ai: true, grounded: true, extraction: null, conversation_id: id };
      setTurns(list); setChat(id); setError(undefined);
    } catch (e) { setError(e); }
  };
  const fresh = () => { setTurns([]); setChat(null); };
  const send = (q: string) => { if (q.trim().length < 2 || ask.isPending) return; setTurns((t) => [...t, { q: q.trim() }]); setText(""); ask.mutate(q.trim()); };
  return (
    <Page title="Ask the agent" intro="Answers come from recorded data and monitoring results of the selected network. Chats are saved for you only; passwords and keys are removed first. To save a note, start with “Remember that …”.">
      {(!!saved.data?.length || turns.length > 0) && <details className="panel px-4 py-3"><summary className="font-semibold">Earlier chats <span className="font-normal text-muted">{saved.data?.length ?? 0}</span></summary>
        <ul className="mt-2 flex max-h-64 flex-col overflow-auto">{saved.data?.map((s) => <li key={s.id} className="flex items-center justify-between gap-3"><button className={`min-w-0 truncate py-1 text-left hover:underline ${s.id === chat ? "font-semibold" : ""}`} onClick={() => openChat(s.id)}>{s.title}</button><span className="flex shrink-0 items-center gap-2 text-[13px] text-muted">{when(s.updated_at)}<Button kind="quiet" onClick={async () => { await api(`/conversations/${s.id}`, { method: "DELETE" }).catch(setError); if (s.id === chat) fresh(); qc.invalidateQueries({ queryKey: ["g", group!.id, "/conversations"] }); }}>Delete</Button></span></li>)}</ul></details>}
      {turns.length > 0 && <Button className="self-start" onClick={fresh}>New chat</Button>}
      <ErrorNote error={error} />
      {!turns.length && <div className="flex flex-wrap gap-2">{["What information is missing from my transmission plan?", "What is the primary path of a customer?", "Which incidents did I report last week?", "Which certificates expire soon?"].map((s) => <Button key={s} className="text-left whitespace-normal!" onClick={() => send(s)}>{s}</Button>)}</div>}
      <div className="flex flex-col gap-6" aria-live="polite">
        {turns.map((t, i) => (
          <article key={i} className="flex flex-col gap-3">
            <p dir="auto" className="text-[16px] font-semibold">{t.q}</p>
            {!t.a ? <p className="text-muted">Looking it up. On a CPU this can take a minute.</p> : (
              <>
                {!t.a.ai && <Note tone="warn">Answered without the AI model, from stored data only.</Note>}
                {t.a.ai && !t.a.grounded && <Note tone="warn">No network data was looked up for this answer, so do not treat it as a fact about your network.</Note>}
                <p dir="auto" className="max-w-[75ch] text-[15px] leading-relaxed whitespace-pre-wrap">{t.a.answer}</p>
                {t.a.save && <Note tone={t.a.save.ok ? "ok" : "warn"}>{t.a.save.ok ? <>The server confirmed the note. <Link className="underline" to="/notes">See notes</Link></> : "Nothing was saved."}</Note>}
                {t.a.topologies.map((g) => <section key={g.client_id} className="flex flex-col gap-2"><h2><Link className="hover:underline" to={`/clients/${g.client_id}`}>{g.client}</Link></h2><TopologyView data={g} height={400} /></section>)}
                {!!t.a.extraction && <Note>A record was prepared but not saved. Paste the description on <Link className="underline" to="/voice">Teach by voice</Link> to check and save it.</Note>}
                {!!t.a.tools.length && <p className="text-[13px] text-muted">Looked up: {[...new Set(t.a.tools.map((x) => x.tool.replaceAll("_", " ") + (x.ok ? "" : " (nothing found)")))].join(", ")}</p>}
              </>)}
          </article>))}
        <div ref={end} />
      </div>
      <ErrorNote error={ask.error} />
      <form className="sticky bottom-4 flex gap-2" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input dir="auto" className="input min-h-11" aria-label="Your question" placeholder="Type your question" value={text} onChange={(e) => setText(e.target.value)} />
        <Button type="submit" kind="main" disabled={ask.isPending || text.trim().length < 2}>Ask</Button>
      </form>
    </Page>
  );
}
