import { afterEach, beforeEach, expect, test, vi } from "vitest";

let answers: unknown[] = [];
const pending: number[] = [];
vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(async (cmd: string, a: { count: number }) => { if (cmd === "pending") { pending.push(a.count); return; } return answers.length > 1 ? answers.shift() : answers[0]; }) }));
import { setTransport } from "@web/api";
import { pauses, transport } from "../bridge";
import { dropAll, resume, send, useUploads } from "../uploads";
import { renderHook } from "@testing-library/react";

beforeEach(() => { setTransport(transport); pauses.retry = []; pending.length = 0; });
afterEach(dropAll);
const tick = () => new Promise((r) => setTimeout(r, 20));

test("an upload waits while the server is away and is stored afterwards", async () => {
  answers = [{ status: 0, data: { detail: "The server cannot be reached.", kind: "unreachable" } }, { status: 201, data: { id: 7 } }];
  const { result } = renderHook(useUploads), p = send(new File(["x"], "a.txt"), 1);
  await tick();
  expect(result.current[0]).toMatchObject({ state: "waiting" });
  expect(pending.at(-1)).toBe(1); // closing the window now asks first
  const { hooks } = await import("../bridge"); hooks.online(true); resume();
  expect(await p).toMatchObject({ state: "stored", doc: 7, file: null });
  await tick(); expect(pending.at(-1)).toBe(0);
});

test("the same file is reported and not stored twice", async () => {
  answers = [{ status: 409, data: { detail: { message: "The same file is already stored as plan.txt", duplicate_of: 3 } } }];
  expect(await send(new File(["x"], "b.txt"), 1)).toMatchObject({ state: "duplicate", doc: 3 });
});

test("a refused file never reaches the server", async () => {
  answers = [new Error("must not be called")];
  expect(await send(new File(["x"], "virus.exe"), 1)).toMatchObject({ state: "failed" });
});
