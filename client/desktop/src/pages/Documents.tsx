import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api, when, type Row } from "@web/api";
import { useApp, useCanEdit, useGroupQuery } from "@web/ctx";
import { Button, Confirm, Empty, ErrorNote, Loading, Note, Page, Scroll } from "@web/ui";
import { download } from "../bridge";
import { DOCS } from "../files";
import { clearFinished, removeItem, resume, send, useUploads } from "../uploads";

export const size = (n: number) => (n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.ceil(n / 1024)} KB`);
const STATE = { waiting: "Waiting", sending: "Uploading…", stored: "Stored", duplicate: "Already stored", failed: "Not stored" };

export function Queue() {
  const gid = useApp().group!.id, items = useUploads().filter((i) => i.gid === gid);
  if (!items.length) return null;
  const open = items.some((i) => i.state === "waiting"), over = items.some((i) => !["waiting", "sending"].includes(i.state));
  return (
    <section className="flex flex-col gap-2" aria-live="polite"><div className="flex items-center justify-between gap-3"><h2>Uploads</h2><span>{open && <Button kind="quiet" onClick={resume}>Try now</Button>}{over && <Button kind="quiet" onClick={clearFinished}>Clear finished</Button>}</span></div>
      <Scroll><table className="tbl"><tbody>{items.map((i) => <tr key={i.n}><td className="font-semibold">{i.name}</td><td className="text-muted">{size(i.size)}</td><td className={i.state === "failed" ? "text-down" : i.state === "stored" ? "text-live" : ""}>{STATE[i.state]}</td><td className="text-[13px]">{i.note}{i.state === "waiting" && i.note && " It is sent when the connection is back."}</td><td className="text-right">{i.state === "waiting" && <Button kind="quiet" onClick={() => removeItem(i.n)}>Cancel</Button>}</td></tr>)}</tbody></table></Scroll>
      {open && <p className="text-[13px] text-muted">Waiting files are kept in memory only. Keep the program open until they are stored.</p>}</section>
  );
}

export function Documents() {
  const gid = useApp().group!.id, edit = useCanEdit(), qc = useQueryClient(), q = useGroupQuery<Row[]>("/documents"), input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false), [del, setDel] = useState<Row | null>(null), [saved, setSaved] = useState(""), [error, setError] = useState<unknown>(), [s, setS] = useState("");
  const add = (l: FileList | null) => Array.from(l ?? []).forEach((f) => void send(f, gid));
  const save = async (d: Row) => { setError(undefined); setSaved(""); try { const p = await download(`/documents/${d.id}/download`, d.filename); if (p) setSaved(p); } catch (e) { setError(new Error(String(e))); } };
  const rows = q.data?.filter((d) => `${d.filename} ${d.description}`.toLowerCase().includes(s.toLowerCase()));
  return (
    <Page title="Documents" intro="Files of this network. They are stored on the server, not on this computer." actions={edit && <Button kind="main" onClick={() => input.current?.click()}>Upload files</Button>}>
      <input ref={input} type="file" hidden multiple accept={DOCS.join(",")} aria-label="Documents" onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
      {edit && <div className={`rounded-lg border border-dashed px-4 py-5 text-center text-muted ${over ? "border-primary bg-sunken" : "border-line"}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); add(e.dataTransfer.files); }}>Drop files here. Up to 10 MB each. Files with private keys are refused before they leave this computer.</div>}
      <Queue /><ErrorNote error={error ?? q.error} />{saved && <Note tone="ok">Saved as {saved}</Note>}
      {q.isPending ? <Loading /> : !q.data?.length ? <Empty>No documents yet.</Empty> : <>
        <input className="input max-w-xs" type="search" aria-label="Find a document" placeholder="Find a document" value={s} onChange={(e) => setS(e.target.value)} />
        <Scroll><table className="tbl"><thead><tr><th>File</th><th>Size</th><th>Uploaded</th><th><span className="sr-only">Actions</span></th></tr></thead><tbody>{rows?.map((d) => <tr key={d.id}><td className="font-semibold">{d.filename}{d.description && <span className="block text-[13px] font-normal text-muted">{d.description}</span>}</td><td className="text-muted">{size(d.size)}</td><td className="text-muted">{when(d.created_at)}</td>
          <td className="text-right whitespace-nowrap"><Button kind="quiet" onClick={() => save(d)}>Save a copy</Button>{edit && <Button kind="quiet" onClick={() => setDel(d)}>Delete</Button>}</td></tr>)}{!rows?.length && <tr><td colSpan={4} className="text-muted">No document matches.</td></tr>}</tbody></table></Scroll></>}
      {del && <Confirm title={`Delete ${del.filename}?`} text="The file is deleted from the server for ever." action="Delete" onClose={() => setDel(null)} onYes={async () => { await api(`/documents/${del.id}`, { method: "DELETE" }); await qc.invalidateQueries({ queryKey: ["g", gid, "/documents"] }); }} />}
    </Page>
  );
}
