/** The server is a MOCK here (fetch is stubbed); these tests cover the interface only. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../App";
import { bits, ticks } from "../Chart";

const user = { id: 1, username: "eng", full_name: "", role: "engineer", permissions: ["records.read", "alerts.ack", "records.write", "assistant.use", "monitoring.manage"], is_active: true, must_change_password: false, group_ids: [1, 2], tenant_id: null as number | null, tenant: null as string | null, last_login_at: null };
const groups = [1, 2].map((id) => ({ id, name: id === 1 ? "Fiber Zone" : "Masjid Group", description: "", authorized_networks: ["10.10.0.0/16"], requested_networks: [], tenant_id: null, tenant: null, custom: {}, clients: 1, devices: 1, transmissions: 1 }));
const client = (id: number, name: string) => ({ id, name, client_code: "", location_id: null, group_id: 1, location: "" });
const node = (id: string, label: string, kind = "router") => ({ id, x: 0, y: 0, data: { kind, label, status: "HEALTHY", verification: "VERIFIED" } });
const path = (kind: string, vlan: number) => ({ id: vlan, kind, vlan, lan: "", next_hop: "", status: "HEALTHY", confidence: "high", failed_at: "", source_ref: "", last_healthy_at: null, status_evidence: [`${kind} evidence`], verification: "LEARNED", complete: true, verification_evidence: [], source: "manual", checked_at: null, last_verified_at: null, hops: [{ device: "MikroTik-1", unknown: false, ingress: "", egress: "ether1" }] });
const topology = { scope: "client", client: "Azam Fiber", client_id: 1, missing: [], paths: [path("primary", 100), path("backup", 200)], nodes: [node("d1", "MikroTik-1"), node("gap", "Unknown hop", "unknown"), node("client", "Azam Fiber", "client")], edges: [] };

const tx = (over = {}) => ({ id: 1, name: "Main", client: "Azam Fiber", client_id: 1, source: "manual", updated_at: null, notes: "", verification_state: "LEARNED", assessment: { headline: "Primary down, backup healthy", action: "Check the client's traffic.", severity: "major" },
  paths: { primary: { status: "DOWN", failed_at: "SW-1 ether5", devices: ["R1", "SW-1"], vlan: 100 }, backup: { status: "HEALTHY", failed_at: "", devices: ["R2"], vlan: 200 } }, ...over });

let routes: Record<string, unknown>, calls: { url: string; method: string; body: unknown }[], signedIn: boolean;
beforeEach(() => {
  localStorage.clear(); calls = []; signedIn = true;
  routes = {
    "/groups": groups, "/clients?": [client(1, "Azam Fiber"), client(2, "City Hospital")], "/transmissions?": [], "/locations": [], "/devices?": [],
    "/system/status": { ai: { running: true, installed: true, model: "m" }, voice: {} }, "/imports?": [],
    "/monitoring/overview": { devices: {}, paths: {}, tunnels: {}, records: {}, attention: [], alerts: {}, failover: {}, last_check: null },
    "/clients/1/transmission": { client: client(1, "Azam Fiber"), transmissions: [{ transmission: tx(), topology, draft: null }] },
    "/transmissions/1/history": { periods: [], failovers: [] }, "/organizations": [], "/reminders?": [], "/incidents?": [], "/missing-information": [], "/reminder-notifications": [], "/conversations?": [], "/agent/messages": new Response(JSON.stringify({ detail: "Not Found" }), { status: 404 }) /* a server before 1.8.0 */, "/alerts/count": { groups: { "1": 2 }, monitor: { running: true } },
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, o: RequestInit = {}) => {
    const p = url.replace("/api", ""), method = o.method ?? "GET";
    calls.push({ url: p, method, body: typeof o.body === "string" ? JSON.parse(o.body) : o.body });
    const send = (d: unknown, status = 200) => new Response(JSON.stringify(d), { status });
    if (p === "/auth/me") return signedIn ? send(user) : send({ detail: "Not signed in" }, 401);
    if (p === "/auth/login") { const b = JSON.parse(o.body as string); if (b.password !== "good") return send({ detail: "Wrong username or password" }, 401); signedIn = true; return send(user); }
    const key = Object.keys(routes).filter((k) => p.startsWith(k)).sort((a, b) => b.length - a.length)[0];
    const r = routes[`${method} ${p}`] ?? routes[key];
    return r instanceof Response ? r.clone() : r === undefined ? send({ detail: "missing mock " + p }, 500) : send(r);
  }));
});
const open = (at = "/") => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter initialEntries={[at]}><App /></MemoryRouter></QueryClientProvider>);

test("sign in: wrong password is explained, right one opens the overview", async () => {
  signedIn = false; open();
  fireEvent.change(await screen.findByLabelText("Username"), { target: { value: "eng" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "bad" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Wrong username or password");
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "good" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("heading", { name: "Fiber Zone" })).toBeTruthy();
});

test("selecting a group loads only that group", async () => {
  open();
  fireEvent.change(await screen.findByLabelText(/^Network/), { target: { value: "2" } });
  expect(await screen.findByRole("heading", { name: "Masjid Group" })).toBeTruthy();
  await waitFor(() => expect(calls.at(-1)!.url).toContain("group_id=2"));
});

test("client search filters the list", async () => {
  open("/clients");
  await screen.findByText("City Hospital");
  fireEvent.change(screen.getByLabelText("Search customers"), { target: { value: "azam" } });
  expect(screen.queryByText("City Hospital")).toBeNull();
  expect(screen.getByText("Azam Fiber")).toBeTruthy();
});

test("client page draws both paths, the gap and the evidence", async () => {
  open("/clients/1");
  expect(await screen.findByText("Unknown hop")).toBeTruthy();
  expect(screen.getByText("primary evidence")).toBeTruthy();
  expect(screen.getByText("backup evidence")).toBeTruthy();
});

test("import shows row errors and needs a decision before importing", async () => {
  const job = { id: 5, filename: "a.xlsx", status: "preview", total_rows: 2, valid_rows: 1, imported_rows: 0, message: "", rows: [{ row: 2, client: "A", valid: true, complete: true }, { row: 3, client: "B", valid: false }], issues: [{ id: 1, row_number: 3, level: "error", message: "VLAN 'x' is not a number" }] };
  open("/import");
  await screen.findByRole("heading", { name: "Import from Excel" });
  routes["/imports/inspect"] = { sheets: ["A", "B"], sheet: "A", headers: ["Customer", "Remark"], suggested: { Customer: "client" }, fields: [{ field: "client", label: "Client name" }, { field: "notes", label: "Notes" }], sample: [["Azam", "x"]], rows: 2 };
  routes["/imports?"] = job; routes["/imports/5/commit"] = { ...job, status: "committed", imported_rows: 1, message: "Rows left out: 3" };
  fireEvent.change(screen.getByLabelText("Spreadsheet"), { target: { files: [new File(["x"], "a.xlsx")] } });
  fireEvent.change(await screen.findByLabelText("Remark"), { target: { value: "notes" } });
  expect((screen.getByLabelText("Customer") as HTMLSelectElement).value).toBe("client");
  fireEvent.click(screen.getByRole("button", { name: "Check rows" }));
  expect(await screen.findByText("VLAN 'x' is not a number")).toBeTruthy();
  const sent = calls.find((c) => c.url.startsWith("/imports?") && c.method === "POST")!.body as FormData;
  expect(JSON.parse(sent.get("mapping") as string)).toEqual({ Customer: "client", Remark: "notes" });
  const go = screen.getByRole("button", { name: "Import 1 rows" }) as HTMLButtonElement;
  expect(go.disabled).toBe(true);
  routes["/imports?"] = [];
  fireEvent.click(screen.getByRole("checkbox")); fireEvent.click(go);
  expect(await screen.findByText(/Rows left out: 3/)).toBeTruthy();
});

test("voice: text becomes a form, a question is answered, nothing is saved before that", async () => {
  const p = (device: string) => ({ hops: [{ device, ingress: "", egress: "" }], vlan: 100, lan: "", probe_ip: "", next_hop: "" });
  const draft = { client: "Azam Fiber", client_code: "", location: "", notes: "", new_devices: [], primary: p("Mikrotek 1"), backup: p("R2") };
  routes["/voice/extract"] = { draft, issues: [{ level: "question", field: "primary.hops.0", message: "Which device is 'Mikrotek 1'?", options: ["MikroTik-1"] }] };
  open("/voice");
  fireEvent.change(await screen.findByLabelText("What was said"), { target: { value: "Azam Fiber primary ..." } });
  fireEvent.click(screen.getByRole("button", { name: "Read the path from this text" }));
  fireEvent.click(await screen.findByRole("button", { name: "MikroTik-1" }));
  expect((screen.getByLabelText("primary hop 1 device") as HTMLInputElement).value).toBe("MikroTik-1");
  expect(calls.some((c) => c.url.startsWith("/transmissions?") && c.method === "POST")).toBe(false);
});

test("microphone blocked by the browser is explained", async () => {
  open("/voice");
  fireEvent.click(await screen.findByRole("button", { name: "Record" }));
  expect(await screen.findByText(/only allows the microphone on an HTTPS page/)).toBeTruthy();
});

test("server errors are shown, not hidden", async () => {
  routes["/clients?"] = new Response(JSON.stringify({ detail: "Database not available" }), { status: 503 });
  open("/clients");
  expect(within(await screen.findByRole("alert")).getByText("Database not available")).toBeTruthy();
});

test("viewers get no edit actions", async () => {
  user.role = "viewer"; user.permissions = ["records.read"]; open("/clients");
  await screen.findByText("Azam Fiber");
  expect(screen.queryByRole("button", { name: "Add transmission" })).toBeNull();
  expect(screen.queryByRole("link", { name: "By voice" })).toBeNull();
  user.role = "engineer"; user.permissions = ["records.read", "alerts.ack", "records.write", "assistant.use", "monitoring.manage"];
});

test("primary and backup page shows the result, where it failed and the next step", async () => {
  routes["/transmissions?"] = [tx({ id: 2, client: "Good Client", assessment: { headline: "Primary and backup healthy", action: "Nothing to do.", severity: "none" } }), tx()];
  open("/failover");
  const rows = (await screen.findAllByRole("row")).slice(1);
  expect(rows[0].textContent).toContain("Azam Fiber"); // the problem comes first
  expect(rows[0].textContent).toContain("At SW-1 ether5");
  expect(rows[0].textContent).toContain("Check the client's traffic.");
});

test("alerts can be acknowledged and the menu shows how many are new", async () => {
  routes["/alerts?"] = [{ id: 7, event: "Primary path failed", severity: "major", target_name: "Azam Fiber (primary)", client_id: 1, summary: "Primary down, backup healthy", evidence: "a; b", affected: ["Azam Fiber"], detected_at: null, last_seen_at: null, checks_seen: 4, acknowledged_at: null }];
  routes["/alerts/7/acknowledge"] = {};
  open("/alerts");
  fireEvent.click(await screen.findByRole("button", { name: "Acknowledge" }));
  await waitFor(() => expect(calls.some((c) => c.url === "/alerts/7/acknowledge" && c.method === "POST")).toBe(true));
  expect(await screen.findByText(/^2$/, { selector: "nav span" })).toBeTruthy();
});

test("a stopped monitor is announced on every page", async () => {
  routes["/alerts/count"] = { groups: {}, monitor: { running: false, last_seen: null } };
  open("/clients");
  expect(await screen.findByText(/Monitoring is not running/)).toBeTruthy();
});

test("a client sees its workspace and no administration", async () => {
  Object.assign(user, { role: "client", tenant_id: 5, tenant: "Fiber Zone Ltd", permissions: ["records.read", "records.write", "secrets.use"] });
  routes["/reminder-notifications"] = [{ id: 1, group_id: 1, text: "x" }];
  open("/accounts");
  expect(await screen.findByLabelText(/^Fiber Zone Ltd/)).toBeTruthy();
  const nav = screen.getByRole("navigation", { name: "Main" });
  for (const x of ["Our account", "Secrets", "Incidents", "Notes and documents"]) expect(within(nav).getByText(x)).toBeTruthy();
  for (const x of ["Client accounts", "Staff users", "Server health", "Backup and restore"]) expect(within(nav).queryByText(x)).toBeNull();
  expect(calls.some((c) => c.url.startsWith("/tenants"))).toBe(false); // the page itself does not open either
  expect(await screen.findByText("1", { selector: "nav span" })).toBeTruthy();
  Object.assign(user, { role: "engineer", tenant_id: null, tenant: null, permissions: ["records.read", "alerts.ack", "records.write", "assistant.use", "monitoring.manage"] });
});

test("creating a client account shows the generated password once", async () => {
  Object.assign(user, { role: "admin", permissions: ["records.read", "system.manage", "groups.manage"] });
  routes["/tenants"] = [];
  open("/accounts");
  fireEvent.click(await screen.findByRole("button", { name: "Create client account" }));
  fireEvent.change(screen.getByLabelText("Client name"), { target: { value: "Fiber Zone" } });
  fireEvent.change(screen.getByLabelText("Username"), { target: { value: "fiberzone" } });
  routes["/tenants"] = { id: 1, username: "fiberzone", password: "abcde-fghij" };
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  expect((await screen.findByText(/abcde-fghij/)).textContent).toContain("Username: fiberzone");
  const body = calls.find((c) => c.url === "/tenants" && c.method === "POST")!.body as Record<string, unknown>;
  expect(body).toMatchObject({ name: "Fiber Zone", username: "fiberzone", password: null, max_devices: 200 });
  Object.assign(user, { role: "engineer", permissions: ["records.read", "alerts.ack", "records.write", "assistant.use", "monitoring.manage"] });
});

test("own fields are sent with a record", async () => {
  routes["/notes?"] = []; routes["/documents?"] = [];
  open("/notes");
  fireEvent.click(await screen.findByRole("button", { name: "Write note" }));
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Joint 7" } });
  fireEvent.click(screen.getByRole("button", { name: "Add a field" }));
  fireEvent.change(screen.getByLabelText("Field 1 name"), { target: { value: "Rack" } });
  fireEvent.change(screen.getByLabelText("Field 1 value"), { target: { value: "B4" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.url.startsWith("/notes?") && c.method === "POST")?.body).toMatchObject({ title: "Joint 7", custom: { Rack: "B4" } }));
});

const check = (over = {}) => ({ id: 7, name: "Portal", kind: "https", host: "portal.example.net", port: null, options: { contains: "Welcome" }, state: "DOWN", evidence: "HTTP 500 instead of 200-399", enabled: true, response_ms: 41.5, interval_seconds: 300, timeout_seconds: 10, down_after_failures: 3,
  device_id: null, client_id: null, last_checked_at: null, last_success_at: null, custom: {}, details: { address: "10.10.0.5", assessment: { protocols: { "TLS 1.0": true, "TLS 1.2": true }, weak_ciphers: ["RSA_RC4_128_SHA"] } }, job: null, ...over });

test("a service check shows its result, history and weak encryption", async () => {
  routes["/checks/7"] = check(); routes["/checks/7/history"] = { step: 900, metrics: { response_ms: [{ t: 1000, avg: 40, min: 1, max: 60 }, { t: 1900, avg: 80, min: 1, max: 90 }] } };
  open("/checks/7");
  expect(await screen.findByText("HTTP 500 instead of 200-399")).toBeTruthy();
  expect(screen.getByText(/RSA_RC4_128_SHA/)).toBeTruthy();
  expect((await screen.findByRole("img", { name: /Response time/ })).querySelectorAll("path").length).toBeGreaterThan(1);
  expect(within(screen.getByRole("figure")).getAllByText("80 ms").length).toBeGreaterThan(0); // also readable as a table
});

test("the check form sends only the fields that belong to the kind", async () => {
  routes["/checks?"] = []; routes["/checks?group_id=1"] = [];
  open("/checks");
  fireEvent.click(await screen.findByRole("button", { name: "Add service check" }));
  fireEvent.change(await screen.findByLabelText("What to check"), { target: { value: "dns" } });
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Resolver" } });
  fireEvent.change(screen.getByLabelText("Address or host name"), { target: { value: "10.10.0.53" } });
  fireEvent.change(screen.getByLabelText("Name to resolve"), { target: { value: "www.example.net" } });
  expect(screen.queryByLabelText("Page")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.url.startsWith("/checks?") && c.method === "POST")?.body).toMatchObject({ name: "Resolver", kind: "dns", host: "10.10.0.53", port: null, options: { query: "www.example.net", record: "A" } }));
});

test("the interface is English only and offers no language choice", async () => {
  open("/voice");
  await screen.findByRole("heading", { name: "Teach by voice" });
  expect(screen.queryByLabelText("Spoken language")).toBeNull();
  expect(document.body.textContent).not.toMatch(/Urdu|Hindi|[\u0600-\u06FF\u0900-\u097F]/);
});

test("chart axis and traffic units are clean", () => {
  expect(ticks(87)).toEqual([0, 50, 100]); expect(ticks(4)).toEqual([0, 1, 2, 3, 4]); expect(ticks(0)).toEqual([0, 1]);
  expect([bits(950), bits(1_500_000), bits(2_000_000_000), bits(null)]).toEqual(["950 bit/s", "1.50 Mbit/s", "2 Gbit/s", "not known"]);
});

const task = (over = {}) => ({ id: 7, group_id: 1, group: "Fiber Zone", instruction: "Add R1, password [removed-1]", status: "completed", kind: "store", created_at: "2026-12-27T18:00:00Z", finished_at: "2026-12-27T18:00:05Z", answer: "Saved: R1, checked [[2026-12-27T18:00:00+00:00]]", steps: [{ text: "Saving", state: "done", detail: "1 saved" }], result: { sources: ["devices, read-only"] }, ...over });

test("the agent works without any network, and the network it created is selected", async () => {
  routes["/groups"] = []; routes["/agent/tasks"] = [];
  open("/agent");
  const box = await screen.findByLabelText("Instruction");
  expect(screen.getByRole("button", { name: "Speak" })).toBeTruthy(); // the voice needs no network
  fireEvent.change(box, { target: { value: "Collect my Core Network" } });
  routes["/groups"] = groups; routes["/agent/tasks"] = task({ group_id: 2, group: "Masjid Group" });
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect((screen.getByLabelText(/^Network/) as HTMLSelectElement).value).toBe("2"));
  expect(calls.find((c) => c.method === "POST" && c.url === "/agent/tasks")!.body).toMatchObject({ text: "Collect my Core Network", group_id: null, spoken: false });
});

test("the agent shows progress, result and source, and never the number of a hidden password", async () => {
  routes["/agent/tasks"] = [task(), task({ id: 6, status: "running", answer: "", steps: [{ text: "Reading 2 devices", state: "running", detail: "1 of 2 done" }] })];
  open("/agent");
  expect(await screen.findByText("Add R1, password ••••••", { selector: "li:last-child > div" })).toBeTruthy();
  expect(screen.getByText("Reading 2 devices")).toBeTruthy();
  expect(screen.getByText(/1 of 2 done/)).toBeTruthy();
  expect(screen.getByText(/^Saved: R1, checked/).textContent).not.toContain("[[");
  expect(screen.getAllByText("Source: devices, read-only")[0]).toBeTruthy();
});

test("a server without the agent is named as the reason, not just \"Not Found\"", async () => {
  routes["/agent/tasks"] = new Response(JSON.stringify({ detail: "Not Found" }), { status: 404 });
  open("/agent");
  expect(await screen.findByText(/older version without the agent/)).toBeTruthy();
});

test("agent: a question of the agent is answered with one click, and a running task can be stopped", async () => {
  const t = (over: object) => [{ id: 7, group_id: 1, group: "Fiber Zone", instruction: "Move the switch", status: "partial", kind: "assign", steps: [], plan: [], answer: "Which switch do you mean?", created_at: "2026-12-28T10:00:00Z", finished_at: "2026-12-28T10:00:01Z", result: { choices: ["SW-7", "SW-8"] }, ...over }];
  routes["/agent/tasks"] = t({}); open("/agent");
  fireEvent.click(await screen.findByRole("button", { name: "SW-8" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/agent/tasks" && (c.body as { text: string; timezone: string }).text === "SW-8" && !!(c.body as { timezone: string }).timezone)).toBe(true));
  routes["/agent/tasks"] = t({ status: "running", answer: "", finished_at: null, result: {} });
  fireEvent.click(await screen.findByRole("button", { name: "Stop" }, { timeout: 25_000 }));
  await waitFor(() => expect(calls.some((c) => c.url === "/agent/tasks/7/cancel")).toBe(true));
}, 30_000);

test("agent: a greeting is shown as conversation, not as a completed task; a missing model is said", async () => {
  routes["/agent/tasks"] = [task({ id: 9, instruction: "hi", kind: "chat", status: "answered", answer: "Good morning! What are we working on?", group: "Fiber Zone", steps: [{ text: "The AI model is answering", state: "done", detail: "" }], result: { sources: ["AI model qwen3:8b"], ai: [{ model: "qwen3:8b", seconds: 3.2 }] } })];
  routes["/system/status"] = { ai: { running: true, installed: false, model: "qwen3:8b" }, voice: {} }; open("/agent");
  const li = (await screen.findByText("Good morning! What are we working on?")).closest("li")!;
  expect(li.textContent).not.toMatch(/Completed|step/); expect(li.textContent).toContain("AI model qwen3:8b · 3.2 s");
  expect(await screen.findByText(/The AI model qwen3:8b is not installed on the server/)).toBeTruthy();
});

test("agent: an attached recording becomes text, and is sent like typed words", async () => {
  routes["/agent/tasks"] = []; routes["/voice/transcribe"] = { text: "Create a group called KT", session_id: null }; open("/agent");
  fireEvent.change(await screen.findByLabelText("File for the agent"), { target: { files: [new File(["x"], "note.m4a", { type: "" })] } });
  await waitFor(() => expect((screen.getByLabelText("Instruction") as HTMLTextAreaElement).value).toBe("Create a group called KT"));
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(calls.some((c) => c.url === "/agent/tasks" && (c.body as { spoken?: boolean })?.spoken === true)).toBe(true));
  expect(calls.some((c) => c.url.startsWith("/documents"))).toBe(false);
});

test("settings: an administrator updates the server with a password and orders the AI models", async () => {
  routes["/auth/me"] = undefined; user.role = "admin";
  routes["/monitoring/config"] = { poll_interval_seconds: 60 }; routes["/system/settings"] = { session_hours: 12, fixed: {} };
  routes["/system/update"] = { available: true, current: "1.5.0", latest: "1.6.0", newer: true, checked_at: 1, error: "", waiting: false, status: null };
  routes["/system/ai"] = { models: [], embedding: "bge-m3", default: "qwen3:8b", state: { models: [{ model: "qwen3:8b", running: true, installed: true, external: false }], embedding: { model: "bge-m3", installed: false } } };
  open("/settings");
  fireEvent.click(await screen.findByRole("button", { name: "Update the server to 1.6.0" }));
  fireEvent.change(await screen.findByLabelText("Your password"), { target: { value: "good" } });
  fireEvent.click(screen.getByRole("button", { name: "Update now" }));
  await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.url === "/system/update")?.body).toEqual({ version: "1.6.0", password: "good" }));
  fireEvent.click(screen.getByRole("button", { name: "Add a model" }));
  fireEvent.change(screen.getAllByLabelText("Model")[1], { target: { value: "qwen3:14b" } });
  fireEvent.click(screen.getAllByRole("button", { name: "Move up" })[0]);
  fireEvent.click(screen.getByRole("button", { name: "Save the models" }));
  await waitFor(() => expect((calls.find((c) => c.method === "PUT" && c.url === "/system/ai")?.body as { models: { model: string }[] }).models.map((m) => m.model)).toEqual(["qwen3:14b", "qwen3:8b"]));
  user.role = "engineer";
});

test("sign in: the code of the app is asked for only after the right password", async () => {
  signedIn = false; const plain = fetch; let sent: Record<string, string>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, o: RequestInit = {}) => {
    if (url !== "/api/auth/login") return plain(url, o);
    const b = JSON.parse(o.body as string); sent.push(b);
    if (b.code === "123456") { signedIn = true; return new Response(JSON.stringify(user)); }
    return new Response(JSON.stringify({ detail: { message: b.code ? "The code is wrong" : "Enter the code", second_factor: true } }), { status: 401 });
  }));
  open();
  fireEvent.change(await screen.findByLabelText("Username"), { target: { value: "eng" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "good" } });
  expect(screen.queryByLabelText("Code")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  const code = await screen.findByLabelText("Code"); expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.change(code, { target: { value: "000000" } }); fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect((await screen.findByRole("alert")).textContent).toContain("The code is wrong");
  fireEvent.change(screen.getByLabelText("Code"), { target: { value: "123456" } }); fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("heading", { name: "Fiber Zone" })).toBeTruthy();
  expect(sent.map((s) => s.code)).toEqual([undefined, "000000", "123456"]);
});

test("security: turning two-factor on shows picture, key and recovery codes; the codes must be confirmed", async () => {
  Object.assign(user, { two_factor: false }); routes["/auth/sessions"] = [{ id: 1, program: "Edge on Windows", address: "10.0.0.5", signed_in_at: "2027-01-01T10:00:00Z", last_seen_at: null, ends_at: "2027-01-02T10:00:00Z", this_one: true }];
  routes["/auth/two-factor/setup"] = { key: "ABCDEFGH", qr: ["101", "010", "101"] }; routes["/auth/two-factor/enable"] = { recovery_codes: ["AAAAA-BBBBB", "CCCCC-DDDDD"] };
  open("/password");
  expect(await screen.findByText("Edge on Windows")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
  fireEvent.change(await screen.findByLabelText("Your password"), { target: { value: "good" } }); fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  expect(await screen.findByRole("img", { name: /QR code/ })).toBeTruthy(); expect(screen.getByText("ABCD EFGH")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Code from the app"), { target: { value: "123456" } }); fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
  expect(await screen.findByText("AAAAA-BBBBB")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Done" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByLabelText("I have kept the codes")); fireEvent.click(screen.getByRole("button", { name: "Done" }));
  await waitFor(() => expect(screen.queryByText("AAAAA-BBBBB")).toBeNull());
  delete (user as { two_factor?: boolean }).two_factor;
});

test("secrets: replaced, never shown", async () => {
  user.permissions.push("secrets.use"); routes["/secrets"] = [{ id: 4, name: "WG key", kind: "password", username: "x", updated_at: null }]; open("/secrets");
  expect(await screen.findByText("WG key")).toBeTruthy(); expect(screen.queryByRole("button", { name: "View" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Replace" }));
  fireEvent.change(await screen.findByLabelText("New secret"), { target: { value: "n3w" } }); fireEvent.click(within(screen.getByRole("dialog", { hidden: true })).getByRole("button", { name: "Replace", hidden: true }));
  await waitFor(() => expect(calls.find((c) => c.method === "PUT")).toMatchObject({ url: "/secrets/4", body: { name: "WG key", secret: "n3w" } }));
  user.permissions.pop();
});

test("agent: the words appear while the model writes them, then the finished answer takes their place", async () => {
  const t = (x: object) => task({ id: 21, instruction: "how was your day?", kind: "chat", status: "running", answer: "", finished_at: null, steps: [], result: {}, ...x });
  routes["/agent/tasks"] = [t({})]; routes["/agent/live/21"] = { done: false, n: 4, text: "Quiet so far, and", steps: [], kind: "chat" }; open("/agent");
  expect(await screen.findByText("Quiet so far, and")).toBeTruthy();
  const done = t({ status: "answered", answer: "Quiet so far, and yours?", finished_at: "2027-01-02T00:00:00Z", result: { sources: ["AI model qwen3:1.7b"], ai: [{ model: "qwen3:1.7b", seconds: 0.9 }], seconds: 1.3 } });
  routes["/agent/tasks"] = [done]; routes["/agent/live/21"] = { done: true, task: done };
  expect(await screen.findByText("Quiet so far, and yours?")).toBeTruthy(); expect(screen.getByText(/AI model qwen3:1.7b · 1.3 s/)).toBeTruthy();
  expect(calls.some((c) => c.url.startsWith("/agent/live/21?after=4") || c.url === "/agent/live/21")).toBe(true);
});

const said = (x: object) => ({ id: 31, text: "hello", status: "answered", kind: "chat", answer: "Hello! How can I help?", result: {}, created_at: "2027-01-02T10:00:00Z", finished_at: "2027-01-02T10:00:01Z", task: null, ...x });
test("conversation: three messages in a row stand there at once, in order, without a card and without waiting", async () => {
  routes["/agent/messages"] = []; routes["/agent/tasks"] = []; open("/agent");
  const box = await screen.findByLabelText("Instruction");
  routes["POST /agent/messages"] = said({ status: "answering", answer: "", finished_at: null }); routes["/agent/messages/31/live"] = { done: false, n: 1, text: null };
  for (const w of ["hello", "its me ehtisham", "founder of uplinko tech"]) { fireEvent.change(box, { target: { value: w } }); fireEvent.keyDown(box, { key: "Enter" }); expect((box as HTMLTextAreaElement).value).toBe(""); }
  for (const w of ["hello", "its me ehtisham", "founder of uplinko tech"]) expect(screen.getAllByText(w).length).toBeGreaterThan(0);
  expect(screen.queryByText(/One moment|Pending|Running/)).toBeNull(); expect(document.querySelector("ol[aria-label=Conversation] .panel")).toBeNull();
  await waitFor(() => expect(calls.filter((c) => c.method === "POST" && c.url === "/agent/messages").map((c) => (c.body as { text: string }).text)).toEqual(["hello", "its me ehtisham", "founder of uplinko tech"]));
  expect(calls.some((c) => c.method === "POST" && c.url === "/agent/tasks")).toBe(false);
});
test("conversation: words appear as they are written, a fact is asked about, and only work has a card", async () => {
  const job = said({ id: 30, text: "Create a group called KT", status: "task", kind: "task", answer: "", task: task({ id: 8, instruction: "Create a group called KT", answer: "Created group KT" }) });
  routes["/agent/messages"] = [said({ status: "answering", answer: "", finished_at: null }), job]; routes["/agent/messages/31/live"] = { done: false, n: 3, text: "Understood, you founded" }; open("/agent");
  expect(await screen.findByText("Understood, you founded")).toBeTruthy(); expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
  const full = said({ kind: "keep", answer: "Understood, you founded Uplinko Tech.\nShall I remember that?", result: { choices: ["Yes, remember it", "No"], sources: ["AI model qwen3:1.7b"], ai: [{ model: "qwen3:1.7b", seconds: 1 }], queue: 0.9, seconds: 2.1 } });
  routes["/agent/messages"] = [full, job]; routes["/agent/messages/31/live"] = { done: true, message: full };
  expect(await screen.findByText(/Shall I remember that\?/, {}, { timeout: 3000 })).toBeTruthy(); expect(screen.getByText(/2.1 s, of these 0.9 s waiting/)).toBeTruthy();
  expect(await screen.findByText("Created group KT", {}, { timeout: 3000 })).toBeTruthy(); expect(document.querySelectorAll("ol[aria-label=Conversation] .panel").length).toBe(1);
  fireEvent.click(screen.getByRole("button", { name: "Yes, remember it" }));
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url === "/agent/messages" && (c.body as { text: string }).text === "Yes, remember it")).toBe(true));
});
