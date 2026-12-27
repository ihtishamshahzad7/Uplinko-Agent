/** Keeps the shown records in step with the server. The server is the only source of truth: this keeps a position in its change
 *  history, asks what happened after it, and reloads only the affected lists. Everything is in memory and gone when the program closes. */
import type { QueryClient } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import { api, ApiError } from "@web/api";
import { hooks } from "./bridge";

export type Delta = { id: number; object_type: string; object_id: number | null; action: string; by: string; at: string };
type Answer = { position: number; event_position: number; server_time: string; reset: boolean; changes: Delta[]; events: { id: number; target_name: string; new_state: string; at: string }[]; open_alerts: number; due_reminders: number; permissions: string[] };
export type SyncState = { phase: "idle" | "first" | "syncing" | "ok" | "retry"; online: boolean; last: Date | null; since: Date | null; problem: string; nextIn: number; position: number; alerts: number; reminders: number; recent: Delta[]; tooOld: boolean };

const START: SyncState = { phase: "idle", online: true, last: null, since: null, problem: "", nextIn: 0, position: 0, alerts: 0, reminders: 0, recent: [], tooOld: false };
export const EVERY = 15;
const LISTS: Record<string, string[]> = {
  locations: ["/locations", "/topology", "/transmissions", "/backup-intelligence", "/missing-information"], organizations: ["/organizations", "/clients"], lans: ["/lans"], vlans: ["/vlans"], network_services: ["/services", "/backup-intelligence", "/information"],
  wireguard_sites: ["/wireguard", "/missing-information"], wireguard_peers: ["/wireguard", "/missing-information"], notes: ["/notes", "/information"], documents: ["/documents", "/information"], secrets: ["/secrets"],
  incidents: ["/incidents", "/information"], reminders: ["/reminders"], conversations: ["/conversations"],
};

let state = START, qc: QueryClient | null = null, gid = 0, events = 0, timer: ReturnType<typeof setTimeout> | undefined, failures = 0, running: Promise<void> | null = null, again = false;
const listeners = new Set<() => void>();
const set = (s: Partial<SyncState>) => { state = { ...state, ...s }; listeners.forEach((f) => f()); };

/** Lists to reload for some changes; null = everything. */
export function affected(changes: { object_type: string; action: string }[]): string[] | null {
  const out = new Set<string>();
  for (const c of changes) {
    const l = c.object_type ? LISTS[c.object_type] : c.action.startsWith("document_") ? LISTS.documents : ["login", "logout", "login_failed", "assistant_query"].includes(c.action) ? [] : undefined;
    if (!l) return null;
    l.forEach((x) => out.add(x));
  }
  return [...out];
}

async function reload(lists: string[] | null, live: boolean) {
  await qc!.invalidateQueries({ predicate: ({ queryKey: k }) => {
    if (k[0] === "me") return false;
    if (k[0] !== "g") return lists === null || live;
    if (k[1] !== gid) return false;
    const path = String(k[2]);
    return lists === null || lists.some((l) => path.startsWith(l)) || (live && ["/monitoring", "/alerts", "/transmissions", "/devices", "/topology", "/interfaces", "/backup-intelligence", "/wireguard", "/checks"].some((l) => path.startsWith(l)));
  } });
}

async function run() {
  const g = gid;
  set({ phase: state.last ? "syncing" : "first" });
  try {
    const a = await api<Answer>(`/sync?group_id=${g}&since=${state.position}&events_since=${events}`);
    if (g !== gid || !qc) return;
    const fresh = a.changes.filter((c) => c.id > state.position), late = a.changes.filter((c) => c.id <= state.position && !state.recent.some((r) => r.id === c.id)), news = [...fresh, ...late];
    if (a.reset) await reload(null, true);
    else if (news.length || a.events.length || a.open_alerts !== state.alerts) await reload(affected(news), a.events.length > 0 || a.open_alerts !== state.alerts);
    if (g !== gid) return;
    // Only now do the shown records really belong to this position.
    events = a.event_position; failures = 0;
    set({ phase: "ok", online: true, since: null, last: new Date(), problem: "", position: a.position, alerts: a.open_alerts, reminders: a.due_reminders, recent: [...news.reverse(), ...state.recent].slice(0, 50), nextIn: EVERY, tooOld: false });
  } catch (e) {
    if (g !== gid) return;
    failures++;
    set({ phase: "retry", problem: e instanceof Error ? e.message : "Unknown problem", nextIn: Math.min(60, 5 * 2 ** (failures - 1)), tooOld: e instanceof ApiError && e.status === 404 });
  }
}

/** Synchronise now. Calls during a run are answered by one more run afterwards. */
export function syncNow(): Promise<void> {
  if (!gid || !qc) return Promise.resolve();
  if (running) { again = true; return running; }
  clearTimeout(timer);
  running = run().finally(() => {
    running = null;
    if (!gid) return;
    if (again) { again = false; void syncNow(); } else timer = setTimeout(syncNow, state.nextIn * 1000);
  });
  return running;
}

export function startSync(client: QueryClient, group: number) {
  if (qc === client && gid === group) return;
  stopSync(); qc = client; gid = group;
  void syncNow();
}
export function stopSync() { clearTimeout(timer); gid = 0; events = 0; failures = 0; again = false; set(START); }

let soon: ReturnType<typeof setTimeout> | undefined;
hooks.seen = () => state.position;
hooks.changed = () => { clearTimeout(soon); soon = setTimeout(syncNow, 50); };
hooks.online = (ok, why) => {
  if (ok === state.online) return;
  set(ok ? { online: true, since: null } : { online: false, since: new Date(), problem: why ?? "" });
  if (ok) void syncNow();
};
const subscribe = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f); }; };
export const getSync = () => state;
export const onSync = subscribe;
export const useSync = () => useSyncExternalStore(subscribe, getSync);
