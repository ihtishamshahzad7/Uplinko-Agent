import { beforeEach, expect, test, vi } from "vitest";

const calls: { cmd: string; args: any; opt?: any }[] = []; // eslint-disable-line
let answers: unknown[] = [];
vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(async (cmd: string, args: unknown, opt: unknown) => { calls.push({ cmd, args, opt }); const a = answers.length > 1 ? answers.shift() : answers[0]; if (a instanceof Error) throw a; return a; }) }));
import { api, setTransport } from "@web/api";
import { hooks, pauses, transport } from "../bridge";

const ok = (data: unknown = {}, status = 200) => ({ status, data }), gone = { status: 0, data: { detail: "The server cannot be reached.", kind: "unreachable" } };
beforeEach(() => { calls.length = 0; answers = [ok()]; pauses.retry = [0, 0]; pauses.busy = 0; setTransport(transport); hooks.seen = () => 0; hooks.changed = () => {}; hooks.online = () => {}; hooks.conflict = () => Promise.resolve(false); });

test("a repeated creation carries the same key until the server has answered", async () => {
  answers = [gone, gone, ok({ id: 1 }, 201)];
  await api("/notes?group_id=1", { body: { title: "x" } });
  expect(new Set(calls.map((c) => c.args.key)).size).toBe(1);
  expect(calls).toHaveLength(3);
  answers = [ok({ id: 2 }, 201)];
  await api("/notes?group_id=1", { body: { title: "x" } }); // a new wish with the same text is a new record
  expect(calls[3].args.key).not.toBe(calls[0].args.key);
});

test("pressing save again after a lost connection does not create a second record", async () => {
  answers = [gone];
  await expect(api("/notes?group_id=1", { body: { title: "x" } })).rejects.toThrow("cannot be reached");
  answers = [ok({ id: 1 }, 201)];
  await api("/notes?group_id=1", { body: { title: "x" } });
  expect(calls.at(-1)!.args.key).toBe(calls[0].args.key);
});

test("a change is not repeated by itself, because the first try may have worked", async () => {
  answers = [gone];
  await expect(api("/devices/1", { method: "PUT", body: {} })).rejects.toThrow();
  expect(calls).toHaveLength(1);
});

test("changes carry the position that the user saw", async () => {
  hooks.seen = () => 42;
  await api("/devices/1", { method: "PUT", body: {} });
  await api("/transmissions?group_id=1", { body: {} });
  await api("/notes?group_id=1", { body: {} });
  expect(calls.map((c) => c.args.seen)).toEqual([42, 42, null]);
});

test("a conflict asks the user and saves only after a clear yes", async () => {
  const conflict = { status: 409, data: { detail: { message: "root changed this", conflict: { by: "root", at: "", changes: {}, seen: 77 } } } };
  answers = [conflict];
  await expect(api("/devices/1", { method: "PUT", body: { name: "a" } })).rejects.toThrow("not saved");
  expect(calls).toHaveLength(1);
  hooks.conflict = () => Promise.resolve(true);
  answers = [conflict, ok({ id: 1 })];
  await api("/devices/1", { method: "PUT", body: { name: "a" } });
  expect(calls.at(-1)!.args.seen).toBe(77);
});

test("a request that is still being processed is asked for again", async () => {
  answers = [{ status: 409, data: { detail: "The same request is still being processed" } }, ok({ id: 5 }, 201)];
  expect(await api("/notes?group_id=1", { body: {} })).toEqual({ id: 5 });
});

test("files are sent as raw bytes with their form", async () => {
  const f = new FormData(); f.append("file", new File(["hello"], "a.txt"));
  await api("/documents?group_id=1", { form: f });
  const c = calls[0];
  expect(c.cmd).toBe("upload");
  expect(c.opt.headers["x-path"]).toBe("/documents?group_id=1");
  expect(c.opt.headers["x-type"]).toMatch(/^multipart\/form-data; boundary=/);
  expect(new TextDecoder().decode(c.args)).toContain("hello");
});

test("a lost connection is reported, and so is its return", async () => {
  const seen: boolean[] = []; hooks.online = (x) => { seen.push(x); };
  answers = [gone]; await api("/x").catch(() => 0);
  answers = [ok()]; await api("/x");
  answers = [{ status: 0, data: { detail: "changed", kind: "certificate" } }]; await api("/x").catch(() => 0);
  expect(seen).toEqual([false, true, false]);
});
