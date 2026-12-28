import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, when } from "@web/api";
import { Button, Note } from "@web/ui";
import { attention } from "./bridge";

type Item = { id: number; group_id: number; group: string; severity: string; summary: string; detected_at: string; recovered_at: string | null; acknowledged: boolean };
const KEY = "uplinko-alerts-seen";
const seen = (): number[] => { try { return JSON.parse(localStorage.getItem(KEY) ?? "[]"); } catch { return []; } };
const keep = (ids: number[]) => { try { localStorage.setItem(KEY, JSON.stringify(ids.slice(-500))); } catch { /* it is only shown again */ } };

/** New alerts of every network, on whatever page the user is. Everything stays in this program and on the server. */
export function AlertNotice({ open }: { open: (group: number) => void }) {
  const q = useQuery({ queryKey: ["alert-feed"], queryFn: () => api<Item[]>("/alerts/feed"), refetchInterval: 15_000, refetchIntervalInBackground: true, retry: false });
  const [read, setRead] = useState(seen), called = useRef(new Set<number>()), down = useRef(new Map<number, string>()), [back, setBack] = useState<Item[]>([]);
  const fresh = (q.data ?? []).filter((a) => !a.recovered_at && !a.acknowledged && !read.includes(a.id));
  useEffect(() => {
    if (!q.data) return;
    const news = fresh.filter((a) => !called.current.has(a.id));
    news.forEach((a) => called.current.add(a.id));
    if (news.length) void attention();
    const better = q.data.filter((a) => a.recovered_at && down.current.has(a.id));
    better.forEach((a) => down.current.delete(a.id));
    if (better.length) setBack((b) => [...better, ...b].slice(0, 5));
    q.data.forEach((a) => { if (!a.recovered_at) down.current.set(a.id, a.summary); });
  }, [q.data]);
  const done = (ids: number[]) => { const all = [...read, ...ids]; setRead(all); keep(all); };
  if (!fresh.length && !back.length) return null;
  return (
    <div className="mb-4 flex flex-col gap-2" role="status" aria-label="New alerts">
      {fresh.slice(0, 3).map((a) => <Note key={a.id} tone="error"><div className="flex flex-wrap items-center justify-between gap-3"><span className="min-w-0"><b>{a.group}:</b> {a.summary} <span className="whitespace-nowrap">({when(a.detected_at)})</span></span>
        <span className="flex gap-2"><Button onClick={() => { done([a.id]); open(a.group_id); }}>Open</Button><Button kind="quiet" onClick={() => done([a.id])}>Seen</Button></span></div></Note>)}
      {fresh.length > 3 && <Note tone="error"><div className="flex items-center justify-between gap-3"><span>{fresh.length - 3} more new alerts</span><Button kind="quiet" onClick={() => done(fresh.map((a) => a.id))}>All seen</Button></div></Note>}
      {back.map((a) => <Note key={a.id} tone="ok"><div className="flex items-center justify-between gap-3"><span><b>{a.group}:</b> solved: {a.summary.replace(/\. Backup:.*$/, "")} ({when(a.recovered_at!)})</span><Button kind="quiet" onClick={() => setBack((b) => b.filter((x) => x.id !== a.id))}>Seen</Button></div></Note>)}
    </div>
  );
}
