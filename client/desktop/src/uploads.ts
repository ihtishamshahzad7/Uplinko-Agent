/** Uploads that survive a lost connection. They wait in memory, are sent one after the other, and each is stored once. */
import { useSyncExternalStore } from "react";
import { api, ApiError } from "@web/api";
import { setPending } from "./bridge";
import { refusal } from "./files";
import { getSync, onSync, syncNow } from "./sync";

export type Item = { n: number; gid: number; file: File | null; name: string; size: number; state: "waiting" | "sending" | "stored" | "duplicate" | "failed"; note: string; doc: number | null };
let items: Item[] = [], n = 0, busy = false;
const listeners = new Set<() => void>(), done = new Map<number, (i: Item) => void>();
const set = (l: Item[]) => { items = l; listeners.forEach((f) => f()); void setPending(items.filter((i) => i.state === "waiting" || i.state === "sending").length); };
const change = (id: number, c: Partial<Item>) => {
  set(items.map((i) => (i.n === id ? { ...i, ...c } : i)));
  const i = items.find((x) => x.n === id);
  if (i && ["stored", "duplicate", "failed"].includes(i.state)) { done.get(id)?.(i); done.delete(id); }
};

async function work() {
  if (busy) return;
  busy = true;
  try {
    for (let i; getSync().online && (i = items.find((x) => x.state === "waiting"));) {
      change(i.n, { state: "sending", note: "" });
      const form = new FormData();
      form.append("file", i.file!); form.append("refuse_duplicate", "true");
      try {
        const r = await api<{ id: number; warning?: string }>(`/documents?group_id=${i.gid}`, { form });
        change(i.n, { state: "stored", doc: r.id, file: null, note: r.warning ?? "" });
      } catch (e) {
        const a = e instanceof ApiError ? e : new ApiError(500, "The file could not be sent");
        if (a.status === 0 || a.status === 502 || a.status === 504 || a.status === 401) { change(i.n, { state: "waiting", note: a.message }); break; }
        change(i.n, a.status === 409 && a.message.startsWith("The same file") ? { state: "duplicate", note: a.message, file: null, doc: (a.detail as { duplicate_of?: number })?.duplicate_of ?? null } : { state: "failed", note: a.message, file: null });
      }
    }
  } finally { busy = false; }
}

/** Resolves when the server has answered for good. */
export async function send(file: File, gid: number): Promise<Item> {
  const id = ++n, why = await refusal(file);
  const p = new Promise<Item>((r) => done.set(id, r));
  set([{ n: id, gid, file, name: file.name, size: file.size, state: "waiting", note: "", doc: null }, ...items]);
  if (why) change(id, { state: "failed", note: why, file: null }); else void work();
  return p;
}
export const clearFinished = () => set(items.filter((i) => i.state === "waiting" || i.state === "sending"));
export const removeItem = (id: number) => { done.delete(id); set(items.filter((i) => i.n !== id || i.state === "sending")); };
export const dropAll = () => { done.clear(); set([]); };
export const resume = () => { void work(); };

let was = true;
onSync(() => { const now = getSync().online; if (now && !was) { void work(); void syncNow(); } was = now; });
export const useUploads = () => useSyncExternalStore((f) => { listeners.add(f); return () => { listeners.delete(f); }; }, () => items);
