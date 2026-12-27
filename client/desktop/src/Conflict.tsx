import { useEffect, useState } from "react";
import { when } from "@web/api";
import { Button, Modal } from "@web/ui";
import { hooks, type Change } from "./bridge";

const show = (v: unknown) => (v === null || v === undefined || v === "" ? "empty" : typeof v === "object" ? JSON.stringify(v) : String(v));

/** Asks what to do when someone else changed a record first. Nothing has been saved at that moment. */
export function ConflictDialog() {
  const [q, setQ] = useState<{ message: string; c: Change; answer: (yes: boolean) => void } | null>(null);
  useEffect(() => { hooks.conflict = (message, c) => new Promise((answer) => setQ({ message, c, answer })); return () => { hooks.conflict = () => Promise.resolve(false); }; }, []);
  if (!q) return null;
  const end = (yes: boolean) => { q.answer(yes); setQ(null); }, rows = Object.entries(q.c.changes).filter(([k]) => !["updated_at", "source_ref", "last_verified_at"].includes(k));
  return (
    <Modal title="Someone else changed this record" onClose={() => end(false)}>
      <div className="flex flex-col gap-4">
        <p>{q.message}</p>
        {rows.length ? <table className="tbl"><thead><tr><th>Field</th><th>Before</th><th>Changed to</th></tr></thead><tbody>{rows.map(([k, v]) => <tr key={k}><td>{k.replaceAll("_", " ")}</td><td className="break-all text-muted">{show(v.old)}</td><td className="font-medium break-all">{show(v.new)}</td></tr>)}</tbody></table>
          : <p className="text-muted">{q.c.by} saved it {when(q.c.at)}. The change history shows the details.</p>}
        <div className="flex justify-end gap-2"><Button kind="danger" onClick={() => end(true)}>Save my version over it</Button><Button kind="main" onClick={() => end(false)}>Load the current version</Button></div>
      </div>
    </Modal>
  );
}
