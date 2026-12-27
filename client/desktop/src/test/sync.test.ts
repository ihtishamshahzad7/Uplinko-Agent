import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

let answer: (path: string) => unknown = () => ({});
const paths: string[] = [];
vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(async (cmd: string, a: { path: string }) => { if (cmd !== "api") return null; paths.push(a.path); return answer(a.path); }) }));
import { setTransport } from "@web/api";
import { hooks, pauses, transport } from "../bridge";
import { affected, getSync, startSync, stopSync, syncNow } from "../sync";

const base = { position: 10, event_position: 0, server_time: "", reset: false, changes: [], events: [], open_alerts: 0, due_reminders: 0, permissions: [] };
const change = (id: number, object_type: string) => ({ id, object_type, object_id: 1, action: "update", by: "ali", at: "2026-12-27T10:00:00Z" });
let qc: QueryClient;
beforeEach(() => { vi.useFakeTimers(); setTransport(transport); pauses.retry = []; paths.length = 0; qc = new QueryClient(); });
afterEach(() => { stopSync(); vi.useRealTimers(); });
const settle = () => vi.advanceTimersByTimeAsync(5);

test("the first run loads everything, later runs only what changed", async () => {
  const load = { "/locations": vi.fn(async () => []), "/devices": vi.fn(async () => []), "/notes": vi.fn(async () => []) };
  for (const [k, f] of Object.entries(load)) { await qc.fetchQuery({ queryKey: ["g", 1, k], queryFn: f }); qc.getQueryCache().find({ queryKey: ["g", 1, k] }); }
  const stale = (k: string) => qc.getQueryState(["g", 1, k])!.isInvalidated;
  answer = () => ({ status: 200, data: { ...base, reset: true } });
  startSync(qc, 1); await settle();
  expect(getSync()).toMatchObject({ phase: "ok", position: 10 });
  expect(["/locations", "/devices", "/notes"].map(stale)).toEqual([true, true, true]);
  for (const [k, f] of Object.entries(load)) await qc.fetchQuery({ queryKey: ["g", 1, k], queryFn: f });
  answer = () => ({ status: 200, data: { ...base, position: 12, changes: [change(12, "notes")] } });
  await syncNow();
  expect(paths.at(-1)).toContain("since=10");
  expect(["/locations", "/devices", "/notes"].map(stale)).toEqual([false, false, true]);
  expect(getSync().position).toBe(12);
  expect(getSync().recent[0].by).toBe("ali");
});

test("a failure is retried with growing pauses and the position is kept", async () => {
  answer = () => ({ status: 200, data: { ...base, reset: true } }); startSync(qc, 1); await settle();
  answer = () => ({ status: 0, data: { detail: "The server cannot be reached.", kind: "unreachable" } });
  await syncNow();
  expect(getSync()).toMatchObject({ phase: "retry", online: false, position: 10, nextIn: 5 });
  await vi.advanceTimersByTimeAsync(5100); expect(getSync().nextIn).toBe(10);
  answer = () => ({ status: 200, data: { ...base, position: 11 } });
  await vi.advanceTimersByTimeAsync(10_100);
  expect(getSync()).toMatchObject({ phase: "ok", online: true, position: 11 });
});

test("positions of one network are never used for another", async () => {
  answer = () => ({ status: 200, data: { ...base, reset: true } }); startSync(qc, 1); await settle();
  startSync(qc, 2);
  expect(hooks.seen()).toBe(0);
  await settle(); expect(paths.at(-1)).toContain("group_id=2&since=0");
});

test("unknown kinds of change reload everything", () => {
  expect(affected([{ object_type: "something_new", action: "update" }])).toBeNull();
  expect(affected([{ object_type: "notes", action: "create" }, { object_type: "", action: "document_uploaded" }])).toEqual(["/notes", "/information", "/documents"]);
  expect(affected([{ object_type: "", action: "login" }])).toEqual([]);
});
