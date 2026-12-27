import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, emptyDraft, type Draft, type Issue } from "@web/api";
import { useApp, useCan, useCanEdit } from "@web/ctx";
import { DraftEditor } from "@web/DraftEditor";
import { Button, ErrorNote, Field, Note, Page } from "@web/ui";
import { ending, isWireguard, READABLE, SHEETS, stripSecrets, TEXT } from "../files";
import { send } from "../uploads";

type Origin = "verified" | "provided" | "inferred";
type Base = { kind: string; origin: Origin; exists: boolean; assumptions: string[] };
type Iface = Base & { name: string; description: string; addresses: string[]; vlans: number[] };
type Dev = Base & { name: string; vendor: string; device_type: string; site: string; mgmt_address: string; interfaces: Iface[] };
export type Proposal = { sites: (Base & { name: string; address: string })[]; devices: Dev[]; lans: (Base & { cidr: string; name: string; site: string })[]; vlans: (Base & { vid: number; name: string })[];
  services: (Base & { name: string; type: string; address: string; port: string })[]; connections: string[]; questions: string[]; method: "rules" | "ai"; cut: boolean };

const ORIGIN: Record<Origin, [string, string, string]> = {
  verified: ["Verified", "text-live", "The server read this from the device itself."], provided: ["You provided it", "", "It is written in your text or file. No device has confirmed it."],
  inferred: ["Inferred", "text-degraded", "The AI concluded this. It is not in your text, so check it."] };
const VENDOR: [string, string][] = [["mikrotik", "MikroTik"], ["cisco_ios", "Cisco IOS"], ["cisco_xe", "Cisco IOS XE"], ["cisco_nxos", "Cisco NX-OS"], ["huawei_vrp", "Huawei VRP"], ["huawei_olt", "Huawei OLT"], ["vsol_olt", "VSOL OLT"], ["other", "Other"]];
const TYPE: [string, string][] = [["router", "Router"], ["switch", "Switch"], ["olt", "OLT"], ["other", "Other"]];

export function OriginTag({ item }: { item: Base }) {
  const [t, c, why] = ORIGIN[item.origin];
  return <span className={`text-[13px] font-medium ${c}`} title={why}>{t}{item.exists && <span className="block font-normal text-muted">already recorded</span>}{item.assumptions.length > 0 && <span className="block font-normal text-stale">Assumed: {item.assumptions.slice(0, 4).join(", ").replaceAll("_", " ")}</span>}</span>;
}

/** What the program already knows for certain is not selected again, and what the AI concluded needs a decision. */
const preselect = (i: Base) => !i.exists && i.origin !== "inferred";
type Part = "sites" | "devices" | "lans" | "vlans" | "services";
const PARTS: Part[] = ["sites", "devices", "lans", "vlans", "services"];

function Recorder({ onText, disabled }: { onText: (t: string) => void; disabled: boolean }) {
  const gid = useApp().group!.id, [rec, setRec] = useState(false), [secs, setSecs] = useState(0), [problem, setProblem] = useState(""), r = useRef<MediaRecorder | null>(null), file = useRef<HTMLInputElement>(null);
  const go = useMutation({ mutationFn: (audio: Blob) => { const f = new FormData(); f.append("file", audio, (audio as File).name || "recording.webm"); return api<{ text: string; warning?: string }>(`/voice/transcribe?group_id=${gid}`, { form: f }); }, onSuccess: (x) => onText(x.text) });
  useEffect(() => { if (!rec) return; setSecs(0); const t = setInterval(() => setSecs((s) => s + 1), 1000); return () => clearInterval(t); }, [rec]);
  useEffect(() => () => { if (r.current?.state === "recording") r.current.stop(); }, []);
  const toggle = async () => {
    if (rec) return r.current?.stop();
    setProblem("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true }), parts: Blob[] = [], m = new MediaRecorder(stream);
      m.ondataavailable = (e) => parts.push(e.data);
      m.onstop = () => { stream.getTracks().forEach((t) => t.stop()); setRec(false); go.mutate(new Blob(parts, { type: m.mimeType })); };
      r.current = m; m.start(); setRec(true);
    } catch { setProblem("The microphone could not be used. Allow it in the Windows privacy settings, or choose a recording."); }
  };
  return <><Button kind={rec ? "danger" : "plain"} disabled={disabled || go.isPending} onClick={toggle}>{rec ? `Stop (${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")})` : "Speak"}</Button>
    <Button disabled={disabled || rec || go.isPending} onClick={() => file.current?.click()}>Choose a recording</Button>
    <input ref={file} type="file" hidden accept="audio/*,video/webm" aria-label="Recording" onChange={(e) => { const f = e.target.files?.[0]; if (f) go.mutate(f); e.target.value = ""; }} />
    {go.isPending && <span role="status" className="self-center text-muted">Turning speech into text. This can take a minute.</span>}
    {go.data?.warning && <div className="w-full"><Note tone="warn">{go.data.warning}</Note></div>}
    {(problem || go.error) && <div className="w-full">{problem ? <Note tone="warn">{problem}</Note> : <ErrorNote error={go.error} />}</div>}</>;
}

function Section({ title, count, children }: { title: string; count: number; children: ReactNode }) {
  return count ? <section className="flex flex-col gap-2"><h2>{title} <span className="font-normal text-muted">{count}</span></h2><div className="panel overflow-x-auto"><table className="tbl">{children}</table></div></section> : null;
}

export function Review({ p, source, onSaved, onBack }: { p: Proposal; source: string; onSaved: () => void; onBack: () => void }) {
  const gid = useApp().group!.id, qc = useQueryClient(), [data, setData] = useState(p), [open, setOpen] = useState<number | null>(null);
  const [on, setOn] = useState<Record<Part, boolean[]>>(() => Object.fromEntries(PARTS.map((k) => [k, (p[k] as Base[]).map((i) => preselect(i) || (k === "devices" && (i as Dev).interfaces.some(preselect)))])) as Record<Part, boolean[]>);
  const [ports, setPorts] = useState<boolean[][]>(() => p.devices.map((d) => d.interfaces.map(preselect)));
  const edit = (k: Part, i: number, c: object) => setData((d) => ({ ...d, [k]: (d[k] as object[]).map((x, n) => (n === i ? { ...x, ...c } : x)) }));
  const box = (k: Part, i: number, name: string) => <td className="w-8"><input type="checkbox" aria-label={`Save ${name}`} checked={on[k][i]} onChange={(e) => setOn({ ...on, [k]: on[k].map((x, n) => (n === i ? e.target.checked : x)) })} /></td>;
  const cell = (k: Part, i: number, f: string, v: string, label: string, mono = false) => <td><input className={`input min-w-32 ${mono ? "font-mono" : ""}`} aria-label={label} value={v} onChange={(e) => edit(k, i, { [f]: e.target.value })} /></td>;
  const pickBox = (k: Part, i: number, f: string, v: string, label: string, o: [string, string][]) => <td><select className="input min-w-28" aria-label={label} value={v} onChange={(e) => edit(k, i, { [f]: e.target.value })}>{o.map(([x, t]) => <option key={x} value={x}>{t}</option>)}</select></td>;
  const chosen = PARTS.reduce((a, k) => a + on[k].filter(Boolean).length, 0), addresses = data.devices.some((d, i) => on.devices[i] && d.mgmt_address);
  const save = useMutation({
    mutationFn: () => api<{ created: string[]; kept: string[] }>(`/onboarding/save?group_id=${gid}`, { body: { source,
      sites: data.sites.filter((_, i) => on.sites[i]).map(({ name, address }) => ({ name, address })),
      devices: data.devices.map((d, i) => ({ d, i })).filter(({ i }) => on.devices[i]).map(({ d, i }) => ({ name: d.name, vendor: d.vendor, device_type: d.device_type, site: d.site, mgmt_address: d.mgmt_address, interfaces: d.interfaces.filter((_, n) => ports[i][n]).map(({ name, description, addresses, vlans }) => ({ name, description, addresses, vlans })) })),
      lans: data.lans.filter((_, i) => on.lans[i]).map(({ cidr, name, site }) => ({ cidr, name, site })), vlans: data.vlans.filter((_, i) => on.vlans[i]).map(({ vid, name }) => ({ vid, name })),
      services: data.services.filter((_, i) => on.services[i]).map(({ name, type, address, port }) => ({ name, type, address, port })) } }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["g", gid] }); },
  });
  const head = (...h: string[]) => <thead><tr><th><span className="sr-only">Save</span></th>{h.map((x) => <th key={x}>{x}</th>)}<th>Where it comes from</th></tr></thead>;
  if (save.data) return (
    <section className="flex flex-col gap-3"><Note tone="ok">{save.data.created.length === 1 ? "1 record was" : `${save.data.created.length} records were`} saved on the server{save.data.kept.length > 0 && `; ${save.data.kept.length} already existed and were not changed`}.</Note>
      <p className="text-muted">They stay unverified until the server reads the devices. No device was contacted.</p>
      <div className="flex flex-wrap gap-2"><Button kind="main" onClick={onSaved}>Continue</Button><Link className="inline-flex min-h-9 items-center px-3 underline" to="/devices">See devices</Link></div></section>);
  return (
    <div className="flex flex-col gap-5">
      <Note>{p.method === "rules" ? "This is a device configuration, so it was read by fixed rules and not by the AI." : "The AI read your text. Check each line before you save it."} Nothing is stored yet, and no device is contacted.</Note>
      {p.cut && <Note tone="warn">The text was too long, so only the first part was read. Add the rest in a second step.</Note>}
      {!PARTS.some((k) => p[k].length) && <Note tone="warn">No site, device, LAN, VLAN or service was found in the text.</Note>}
      <Section title="Sites" count={data.sites.length}>{head("Name", "Address")}<tbody>{data.sites.map((x, i) => <tr key={i}>{box("sites", i, x.name)}{cell("sites", i, "name", x.name, "Site name")}{cell("sites", i, "address", x.address, "Site address")}<td><OriginTag item={x} /></td></tr>)}</tbody></Section>
      <Section title="Devices" count={data.devices.length}>{head("Name", "Vendor", "Type", "Site", "Management address", "Interfaces")}<tbody>{data.devices.map((x, i) => [
        <tr key={i}>{box("devices", i, x.name)}{cell("devices", i, "name", x.name, "Device name")}{pickBox("devices", i, "vendor", x.vendor, "Vendor", VENDOR)}{pickBox("devices", i, "device_type", x.device_type, "Type", TYPE)}{cell("devices", i, "site", x.site, "Site")}{cell("devices", i, "mgmt_address", x.mgmt_address, "Management address", true)}
          <td>{x.interfaces.length > 0 && <Button kind="quiet" aria-expanded={open === i} onClick={() => setOpen(open === i ? null : i)}>{ports[i].filter(Boolean).length} of {x.interfaces.length}</Button>}</td><td><OriginTag item={x} /></td></tr>,
        open === i && <tr key={`${i}p`}><td /><td colSpan={7}><ul className="grid max-h-80 gap-x-6 gap-y-1 overflow-auto xl:grid-cols-2">{x.interfaces.map((f, n) => <li key={n} className="flex items-baseline gap-2"><input type="checkbox" aria-label={`Save interface ${f.name}`} checked={ports[i][n]} onChange={(e) => setPorts(ports.map((r, a) => (a === i ? r.map((v, b) => (b === n ? e.target.checked : v)) : r)))} />
          <span><span className="font-mono text-[13px]">{f.name}</span> <span className="text-[13px] text-muted">{[f.description, f.addresses.join(", "), f.vlans.length > 0 && `VLAN ${f.vlans.slice(0, 8).join(", ")}${f.vlans.length > 8 ? " …" : ""}`].filter(Boolean).join(", ")}</span> <OriginTag item={f} /></span></li>)}</ul></td></tr>])}</tbody></Section>
      <Section title="LANs and subnets" count={data.lans.length}>{head("Network", "Name", "Site")}<tbody>{data.lans.map((x, i) => <tr key={i}>{box("lans", i, x.cidr)}{cell("lans", i, "cidr", x.cidr, "Network", true)}{cell("lans", i, "name", x.name, "LAN name")}{cell("lans", i, "site", x.site, "LAN site")}<td><OriginTag item={x} /></td></tr>)}</tbody></Section>
      <Section title="VLANs" count={data.vlans.length}>{head("Number", "Name")}<tbody>{data.vlans.map((x, i) => <tr key={i}>{box("vlans", i, `VLAN ${x.vid}`)}<td className="font-mono">{x.vid}</td>{cell("vlans", i, "name", x.name, "VLAN name")}<td><OriginTag item={x} /></td></tr>)}</tbody></Section>
      <Section title="Services" count={data.services.length}>{head("Name", "Type", "Address", "Port")}<tbody>{data.services.map((x, i) => <tr key={i}>{box("services", i, x.name)}{cell("services", i, "name", x.name, "Service name")}{cell("services", i, "type", x.type, "Service type")}{cell("services", i, "address", x.address, "Service address", true)}{cell("services", i, "port", x.port, "Port", true)}<td><OriginTag item={x} /></td></tr>)}</tbody></Section>
      {addresses && <p className="text-[13px] text-muted">Management addresses are only stored. The server contacts a device after an administrator has approved its address and someone has turned on access for it.</p>}
      <ErrorNote error={save.error} />
      <div className="flex justify-end gap-2"><Button onClick={onBack}>Back to the text</Button><Button kind="main" disabled={!chosen || save.isPending} onClick={() => save.mutate()}>{save.isPending ? "Saving…" : `Save ${chosen} selected`}</Button></div>
    </div>
  );
}

/** Customer paths that the text describes. Each is read and checked by the same form as everywhere else. */
function Paths({ list, onDone }: { list: string[]; onDone: () => void }) {
  const gid = useApp().group!.id, nav = useNavigate(), [i, setI] = useState(0), [r, setR] = useState<{ draft: Draft; issues: Issue[]; n: number } | null>(null);
  const read = useMutation({ mutationFn: (text: string) => api<{ draft: Draft; issues: Issue[] }>(`/voice/extract?group_id=${gid}`, { body: { text } }), onSuccess: (x) => setR({ draft: { ...emptyDraft(), ...x.draft }, issues: x.issues, n: Date.now() }) });
  const next = () => { setR(null); read.reset(); if (i + 1 < list.length) setI(i + 1); else onDone(); };
  return (
    <section className="flex flex-col gap-4"><h2>Customer paths in the text <span className="font-normal text-muted">{i + 1} of {list.length}</span></h2>
      <p className="panel p-3 select-text">{list[i]}</p>
      {!r && <div className="flex flex-wrap items-center gap-2"><Button kind="main" disabled={read.isPending} onClick={() => read.mutate(list[i])}>{read.isPending ? "Reading…" : "Prepare this path"}</Button><Button onClick={next}>Skip</Button>{read.error && <Button onClick={() => setR({ draft: emptyDraft(), issues: [], n: Date.now() })}>Fill the form by hand</Button>}</div>}
      <ErrorNote error={read.error} />
      {r && <DraftEditor key={r.n} initial={r.draft} initialIssues={r.issues.length ? r.issues : undefined} onSaved={(id) => (i + 1 < list.length ? next() : nav(`/clients/${id}`))} />}
    </section>
  );
}

export function Onboarding() {
  const gid = useApp().group!.id, ai = useCan("assistant.use"), edit = useCanEdit(), nav = useNavigate(), file = useRef<HTMLInputElement>(null);
  const [text, setText] = useState(""), [source, setSource] = useState(""), [notes, setNotes] = useState<string[]>([]), [busy, setBusy] = useState(""), [error, setError] = useState<unknown>();
  const [p, setP] = useState<Proposal | null>(null), [answers, setAnswers] = useState<Record<string, string>>({}), [step, setStep] = useState<"text" | "review" | "paths" | "done">("text"), [round, setRound] = useState(0);
  const say = (t: string) => setNotes((n) => [...n, t]), add = (t: string) => setText((x) => (x.trim() ? `${x.trim()}\n\n${t}` : t));
  const propose = useMutation({ mutationFn: (t: string) => { const c = stripSecrets(t); return api<Proposal>(`/onboarding/propose?group_id=${gid}`, { body: { text: c.text } }); }, onSuccess: (r) => { setP(r); setAnswers({}); setRound((n) => n + 1); setStep("review"); } });
  const take = async (files: FileList | null) => {
    setError(undefined); setNotes([]);
    for (const f of Array.from(files ?? [])) {
      const e = ending(f.name);
      setBusy(`Reading ${f.name}…`);
      try {
        if (SHEETS.includes(e)) { say(`${f.name}: spreadsheets are read column by column under "From Excel or CSV".`); continue; }
        if (READABLE.includes(e)) {
          const r = await send(f, gid);
          if (!r.doc) { say(`${f.name}: ${r.note}`); continue; }
          const t = await api<{ text: string; problem: string }>(`/documents/${r.doc}/text`);
          if (t.problem) say(`${f.name} is stored under Documents. ${t.problem}.`); else { add(t.text); setSource(f.name); say(`${f.name} is stored under Documents. Its text is below.`); }
        } else if (TEXT.includes(e)) {
          if (f.size > 500_000) { say(`${f.name}: the text is longer than 500,000 characters. Split the file.`); continue; }
          const raw = await f.text();
          if (isWireguard(raw)) { say(`${f.name} is a WireGuard configuration. Open it under WireGuard, where its keys are dropped before anything is sent.`); continue; }
          const c = stripSecrets(raw);
          add(c.text); setSource(f.name);
          say(`${f.name} was read on this computer.${c.removed ? ` ${c.removed} passwords, keys or communities were taken out.` : ""}`);
        } else {
          const r = await send(f, gid);
          say(r.doc ? `${f.name} is stored under Documents. Pictures and drawings are kept, but not read.` : `${f.name}: ${r.note}`);
        }
      } catch (x) { setError(x); }
    }
    setBusy("");
  };
  const answered = Object.entries(answers).filter(([, a]) => a.trim());
  const again = () => { const t = `${text.trim()}\n\n${answered.map(([q, a]) => `Question: ${q}\nAnswer: ${a.trim()}`).join("\n")}`; setText(t); propose.mutate(t); };
  if (!edit) return <Page title="Add information"><Note tone="warn">Your role can read the records but not change them.</Note></Page>;
  return (
    <Page title="Add information" intro="Describe your network, or give the program your documents. You check and correct everything before it is saved.">
      {step === "text" && <>
        <section className="panel flex flex-col gap-4 p-4">
          <div className="flex flex-wrap gap-2"><Button kind="main" disabled={!!busy} onClick={() => file.current?.click()}>Choose files</Button>{ai && <Recorder disabled={!!busy} onText={(t) => { add(t); setSource("Recording"); }} />}
            <input ref={file} type="file" hidden multiple aria-label="Files" accept={[...TEXT, ...READABLE, ".png", ".jpg", ".jpeg", ".webp", ".vsdx", ".drawio", ".xlsx", ".csv"].join(",")} onChange={(e) => { void take(e.target.files); e.target.value = ""; }} /></div>
          <p className="text-[13px] text-muted">PDF, Word and text files, device configurations (MikroTik export, Cisco or Huawei running configuration), pictures and drawings. Up to 10 MB each.</p>
          {busy && <p role="status" className="text-muted">{busy}</p>}
          {notes.length > 0 && <ul className="flex flex-col gap-1">{notes.map((n, i) => <li key={i}><Note>{n}</Note></li>)}</ul>}
          <ErrorNote error={error} />
          <Field label="Your description" hint="Do not write passwords or keys. If one is in the text, it is taken out before the text is sent.">{(id) => <textarea id={id} rows={11} className="input leading-relaxed" value={text} onChange={(e) => setText(e.target.value)} placeholder="Our main site is Wazirabad with a MikroTik CCR called WZD-CCR-1, management address 10.10.0.1. Azam Fiber is connected through switch SW-1, port 5, on VLAN 100…" />}</Field>
          <div className="flex flex-wrap items-center gap-3"><Button kind={text.trim() ? "main" : "plain"} disabled={text.trim().length < 3 || propose.isPending || !!busy || !ai} onClick={() => propose.mutate(text)}>Read it into records</Button>{propose.isPending && <span role="status" className="text-muted">Reading. The AI model can take a few minutes on a server without a graphics card.</span>}</div>
          {!ai && <Note tone="warn">Your account may not use the assistant. Use the forms or a spreadsheet instead.</Note>}
          <ErrorNote error={propose.error} />
        </section>
        <section className="flex flex-col gap-2"><h2>Other ways</h2><ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">{([["/import", "From Excel or CSV", "Many customers or devices at once"], ["/voice", "One customer path", "Speak or type a primary and backup path"], ["/wireguard", "WireGuard file", "Keys are dropped on this computer"], ["/devices", "By form", "Add a device, then its interfaces"]] as const).map(([to, t, d]) => <li key={to}><button className="panel block h-full w-full p-4 text-left hover:bg-sunken" onClick={() => nav(to)}><span className="font-semibold">{t}</span><span className="block text-[13px] text-muted">{d}</span></button></li>)}</ul></section></>}
      {step === "review" && p && <>
        {p.questions.length > 0 && <section className="panel flex flex-col gap-3 p-4"><h2>Questions</h2>{p.method === "ai" ? <p className="text-muted">Answer what you know, then read the text again. You can also leave them open and save what is clear.</p> : <ul className="list-disc pl-5">{p.questions.map((q) => <li key={q}>{q}</li>)}</ul>}
          {p.method === "ai" && p.questions.map((q) => <Field key={q} label={q}>{(id) => <input id={id} className="input" value={answers[q] ?? ""} onChange={(e) => setAnswers({ ...answers, [q]: e.target.value })} />}</Field>)}
          {p.method === "ai" ? <Button className="self-start" disabled={!answered.length || propose.isPending} onClick={again}>{propose.isPending ? "Reading again…" : "Use my answers"}</Button> : <p className="text-[13px] text-muted">For a device configuration, enter the answer in the table below.</p>}<ErrorNote error={propose.error} /></section>}
        <Review key={round} p={p} source={source || "Description"} onBack={() => setStep("text")} onSaved={() => setStep(p.connections.length ? "paths" : "done")} />
        {p.connections.length > 0 && !PARTS.some((k) => p[k].length) && <Button className="self-start" onClick={() => setStep("paths")}>Continue with {p.connections.length} customer paths</Button>}</>}
      {step === "paths" && p && <Paths list={p.connections} onDone={() => setStep("done")} />}
      {step === "done" && <section className="flex flex-col gap-3"><Note tone="ok">Done. The records are on the server.</Note><div className="flex flex-wrap gap-2"><Button kind="main" onClick={() => { setText(""); setP(null); setNotes([]); setSource(""); setStep("text"); }}>Add more</Button><Button onClick={() => nav("/topology")}>See the topology</Button></div></section>}
    </Page>
  );
}
