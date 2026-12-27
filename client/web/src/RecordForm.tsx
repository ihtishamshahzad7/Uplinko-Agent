import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api } from "./api";
import { Button, ErrorNote, Field, Modal } from "./ui";

/** ISO time to the value of a datetime-local input, in the browser's time zone. */
export function localInput(iso?: string | null) {
  if (!iso) return "";
  const d = new Date(iso);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

/** The user's own fields, for information that has no place in the form. */
export function CustomFields({ value, onChange }: { value: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const [rows, setRows] = useState<[string, string][]>(() => Object.entries(value));
  const change = (r: [string, string][]) => { setRows(r); onChange(Object.fromEntries(r.filter(([k]) => k.trim()))); };
  return (
    <fieldset className="flex flex-col gap-2"><legend className="mb-1 font-medium">Own fields</legend>
      {rows.map(([k, x], i) => (
        <div key={i} className="grid grid-cols-[1fr_1.5fr_auto] gap-2">
          <input className="input" aria-label={`Field ${i + 1} name`} placeholder="Name" value={k} onChange={(e) => change(rows.map((r, n) => (n === i ? [e.target.value, r[1]] : r)))} />
          <input className="input" aria-label={`Field ${i + 1} value`} placeholder="Value" value={x} onChange={(e) => change(rows.map((r, n) => (n === i ? [r[0], e.target.value] : r)))} />
          <Button kind="quiet" onClick={() => change(rows.filter((_, n) => n !== i))}>Remove</Button>
        </div>))}
      <Button className="self-start" onClick={() => setRows([...rows, ["", ""]])}>Add a field</Button>
      <p className="text-[13px] text-muted">Do not enter passwords or keys here; store them under Secrets.</p>
    </fieldset>
  );
}

export function CustomList({ value }: { value?: Record<string, string> }) {
  const e = Object.entries(value ?? {});
  return e.length ? <dl className="flex flex-wrap gap-x-6 gap-y-1 text-[13px]">{e.map(([k, v]) => <div key={k}><dt className="text-muted">{k}</dt><dd className="break-words">{v}</dd></div>)}</dl> : null;
}

export const custom: F = { key: "custom", label: "Own fields", type: "custom" };

export type F = { key: string; label: string; type?: "text" | "password" | "number" | "select" | "check" | "lines" | "area" | "multi" | "custom" | "datetime" | "tags"; options?: [string | number, string][]; hint?: string; required?: boolean; nullable?: boolean; mono?: boolean; show?: (v: Values) => boolean };
/* eslint-disable-next-line @typescript-eslint/no-explicit-any */
export type Values = Record<string, any>;

export function RecordForm({ title, fields, initial, submit, action = "Save", onClose, onDone }: { title: string; fields: F[]; initial: Values; submit: (v: Values) => Promise<unknown>; action?: string; onClose: () => void; onDone?: (r: unknown) => void }) {
  const [v, setV] = useState<Values>(() => Object.fromEntries(fields.map((f) => [f.key, f.type === "tags" ? (initial[f.key] ?? []).join(", ") : f.type === "datetime" ? localInput(initial[f.key]) : f.type === "lines" ? (initial[f.key] ?? []).join("\n") : initial[f.key] ?? (f.type === "check" ? false : f.type === "multi" ? [] : f.type === "custom" ? {} : "")])));
  const [error, setError] = useState<unknown>(), [busy, setBusy] = useState(false), qc = useQueryClient();
  const set = (k: string, x: unknown) => setV((o) => ({ ...o, [k]: x }));
  const go = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError(undefined);
    const out: Values = {};
    for (const f of fields) {
      let x = v[f.key];
      if (f.type === "datetime") x = x ? new Date(x).toISOString() : null;
      else if (f.type === "lines" || f.type === "tags") x = x.split(/[\n,]/).map((s: string) => s.trim()).filter(Boolean);
      else if (f.type === "number") x = x === "" ? null : Number(x);
      else if (f.nullable && x === "") x = null;
      else if (f.type === "select" && typeof f.options?.find((o) => String(o[0]) === String(x))?.[0] === "number") x = Number(x);
      out[f.key] = x;
    }
    try { const r = await submit(out); qc.invalidateQueries(); onDone?.(r); onClose(); } catch (x) { setError(x); setBusy(false); }
  };
  return (
    <Modal title={title} onClose={onClose}>
      <form onSubmit={go} className="flex flex-col gap-4">
        {fields.filter((f) => !f.show || f.show(v)).map((f) => f.type === "check" ? (
          <label key={f.key} className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={v[f.key]} onChange={(e) => set(f.key, e.target.checked)} /><span>{f.label}{f.hint && <span className="block text-[13px] text-muted">{f.hint}</span>}</span></label>
        ) : f.type === "custom" ? <CustomFields key={f.key} value={v[f.key]} onChange={(x) => set(f.key, x)} /> : f.type === "multi" ? (
          <fieldset key={f.key}><legend className="mb-1 font-medium">{f.label}</legend><div className="flex flex-col gap-1">{f.options?.map(([o, t]) => <label key={o} className="flex gap-2"><input type="checkbox" checked={v[f.key].includes(o)} onChange={(e) => set(f.key, e.target.checked ? [...v[f.key], o] : v[f.key].filter((x: unknown) => x !== o))} />{t}</label>)}</div>{f.hint && <p className="text-[13px] text-muted">{f.hint}</p>}</fieldset>
        ) : (
          <Field key={f.key} label={f.label} hint={f.hint}>{(id) => {
            const p = { id, className: `input ${f.mono ? "font-mono" : ""}`, required: f.required, value: v[f.key], onChange: (e: { target: { value: string } }) => set(f.key, e.target.value) };
            if (f.type === "select") return <select {...p}>{f.nullable && <option value="">None</option>}{f.options?.map(([o, t]) => <option key={o} value={o}>{t}</option>)}</select>;
            if (f.type === "lines" || f.type === "area") return <textarea rows={3} {...p} />;
            return <input {...p} type={f.type === "password" ? "password" : f.type === "datetime" ? "datetime-local" : "text"} inputMode={f.type === "number" ? "numeric" : undefined} pattern={f.type === "number" ? "[0-9]*" : undefined} autoComplete={f.type === "password" ? "new-password" : "off"} />;
          }}</Field>
        ))}
        <ErrorNote error={error} />
        <div className="flex justify-end gap-2"><Button onClick={onClose}>Cancel</Button><Button type="submit" kind="main" disabled={busy}>{action}</Button></div>
      </form>
    </Modal>
  );
}

/** Create or update depending on whether the record already has an id. */
export const saveRecord = (path: string, gid: number, id?: number) => (body: Values) =>
  id ? api(`${path}/${id}`, { method: "PUT", body }) : api(`${path}?group_id=${gid}`, { body });
