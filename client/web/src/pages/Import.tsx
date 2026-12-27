import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, when, type Row } from "../api";
import { useApp, useGroupQuery } from "../ctx";
import { Button, Empty, ErrorNote, Field, Note, Page, Scroll } from "../ui";

type Info = { sheets: string[]; sheet: string; headers: string[]; suggested: Record<string, string>; fields: { field: string; label: string }[]; sample: string[][]; rows: number };
type Pending = { file: File; kind: string; info: Info; map: Record<string, string> };

export function ImportPage() {
  const { group } = useApp(), gid = group!.id, qc = useQueryClient(), input = useRef<HTMLInputElement>(null), past = useGroupQuery("/imports");
  const [job, setJob] = useState<Row | null>(null), [skip, setSkip] = useState(false);
  const upload = useMutation({ mutationFn: (p: Pending) => { const d = new FormData(); d.append("file", p.file); d.append("sheet", p.info.sheet); d.append("kind", p.kind); d.append("mapping", JSON.stringify(p.map)); return api<Row>(`/imports?group_id=${gid}`, { form: d }); }, onSuccess: (r) => { setJob(r); setDraft(null); setSkip(false); qc.invalidateQueries({ queryKey: ["g", gid, "/imports"] }); } });
  const [draft, setDraft] = useState<Pending | null>(null), [kind, setKind] = useState("transmissions");
  const look = useMutation({
    mutationFn: async ({ file, sheet, kind }: { file: File; sheet: string; kind: string }) => { const d = new FormData(); d.append("file", file); d.append("sheet", sheet); d.append("kind", kind); return { file, kind, info: await api<Info>("/imports/inspect", { form: d }) }; },
    onSuccess: (r) => { setJob(null); setDraft({ ...r, map: r.info.suggested }); },
  });
  const open = useMutation({ mutationFn: (id: number) => api<Row>(`/imports/${id}`), onSuccess: setJob });
  const commit = useMutation({ mutationFn: () => api<Row>(`/imports/${job!.id}/commit?skip_invalid=${skip}`, { method: "POST" }), onSuccess: (r) => { setJob(r); qc.invalidateQueries({ queryKey: ["g", gid] }); } });
  const bad = job ? job.total_rows - job.valid_rows : 0;
  const issues = (n: number): Row[] => job?.issues.filter((i: Row) => i.row_number === n) ?? [];
  return (
    <Page title="Import from Excel" intro={`Rows are checked first. Nothing is added to ${group!.name} until you confirm.`} actions={<><a className="inline-flex min-h-9 items-center rounded-md border border-line bg-surface px-3 font-medium hover:bg-sunken" href="/api/imports/template">Download template</a><Button kind="main" disabled={look.isPending} onClick={() => input.current?.click()}>{look.isPending ? "Reading…" : "Choose file"}</Button></>}>
      <input ref={input} type="file" hidden accept=".xlsx,.csv" aria-label="Spreadsheet" onChange={(e) => { const f = e.target.files?.[0]; if (f) look.mutate({ file: f, sheet: "", kind }); e.target.value = ""; }} />
      <ErrorNote error={look.error ?? upload.error ?? open.error} />
      {draft && (
        <section className="panel flex flex-col gap-4 p-4"><h2>{draft.file.name} <span className="font-normal text-muted">{draft.info.rows} rows</span></h2>
          <div className="flex flex-wrap gap-4">
            <Field label="Content">{(id) => <select id={id} className="input" value={draft.kind} onChange={(e) => { setKind(e.target.value); look.mutate({ file: draft.file, sheet: draft.info.sheet, kind: e.target.value }); }}><option value="transmissions">Client transmissions</option><option value="devices">Device inventory</option></select>}</Field>
            {draft.info.sheets.length > 1 && <Field label="Sheet">{(id) => <select id={id} className="input" value={draft.info.sheet} onChange={(e) => look.mutate({ file: draft.file, sheet: e.target.value, kind: draft.kind })}>{draft.info.sheets.map((x) => <option key={x}>{x}</option>)}</select>}</Field>}
          </div>
          <p className="text-muted">Choose what each column of your file means. Columns left out are not imported.</p>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{draft.info.headers.map((h, i) => <Field key={h + i} label={h} hint={draft.info.sample.map((r) => r[i]).filter(Boolean).slice(0, 2).join(", ") || undefined}>{(id) => <select id={id} className="input" value={draft.map[h] ?? ""} onChange={(e) => setDraft({ ...draft, map: { ...draft.map, [h]: e.target.value } })}><option value="">Leave out</option>{draft.info.fields.map((f) => <option key={f.field} value={f.field}>{f.label}</option>)}</select>}</Field>)}</div>
          <div className="flex justify-end gap-2"><Button onClick={() => setDraft(null)}>Cancel</Button><Button kind="main" disabled={upload.isPending} onClick={() => upload.mutate(draft)}>{upload.isPending ? "Checking…" : "Check rows"}</Button></div>
        </section>
      )}
      {!draft && !job && !past.data?.length && <Empty>Download the template, fill one row per client with its primary and backup path, then upload it here as .xlsx or .csv.</Empty>}
      {job && (
        <section className="flex flex-col gap-3">
          <h2>{job.filename}</h2>
          {job.status === "preview" && <Note tone={bad ? "warn" : "ok"}>{job.valid_rows} of {job.total_rows} rows can be imported.{bad > 0 && ` ${bad === 1 ? "1 row has" : `${bad} rows have`} errors.`}</Note>}
          {job.status === "committed" && <Note tone="ok">{job.imported_rows} rows imported. {job.message} {job.kind === "devices" ? <Link className="underline" to="/devices">See devices</Link> : <Link className="underline" to="/clients">See clients</Link>}</Note>}
          {job.status === "failed" && <Note tone="error">{job.message}</Note>}
          {issues(1).map((i) => <Note key={i.id} tone="warn">{i.message}</Note>)}
          <Scroll><table className="tbl"><thead><tr><th>Row</th><th>{job.kind === "devices" ? "Device" : "Client"}</th><th>Result</th><th>Messages</th></tr></thead><tbody>
            {job.rows.map((r: Row) => <tr key={r.row}><td className="font-mono">{r.row}</td><td className="font-semibold">{r.client || "missing"}</td><td className={r.valid ? "text-live" : "text-down"}>{r.valid ? (r.complete ? "Ready" : "Ready, incomplete") : "Has errors"}</td>
              <td>{issues(r.row).length ? <ul className="flex flex-col gap-0.5">{issues(r.row).map((i) => <li key={i.id} className={i.level === "error" ? "text-down" : "text-[13px] text-muted"}>{i.message}</li>)}</ul> : ""}</td></tr>)}</tbody></table></Scroll>
          {job.status === "preview" && (
            <div className="flex flex-wrap items-center justify-end gap-3">
              {bad > 0 && job.valid_rows > 0 && <label className="flex items-center gap-2"><input type="checkbox" checked={skip} onChange={(e) => setSkip(e.target.checked)} />Leave out {bad === 1 ? "the row" : `the ${bad} rows`} with errors</label>}
              <Button kind="main" disabled={commit.isPending || !job.valid_rows || (bad > 0 && !skip)} onClick={() => commit.mutate()}>Import {job.valid_rows} rows</Button>
            </div>)}
          <ErrorNote error={commit.error} />
        </section>
      )}
      {!!past.data?.length && <section className="flex flex-col gap-2"><h2>Earlier imports</h2><Scroll><table className="tbl"><tbody>{past.data.map((j) => <tr key={j.id}><td><button className="font-semibold hover:underline" onClick={() => open.mutate(j.id)}>{j.filename}</button></td><td>{{ preview: "Waiting for confirmation", committed: `${j.imported_rows} rows imported`, failed: "Failed, nothing imported" }[j.status as string]}</td><td className="text-muted">{when(j.created_at)}</td></tr>)}</tbody></table></Scroll></section>}
    </Page>
  );
}
