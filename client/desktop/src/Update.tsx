import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { when } from "@web/api";
import { Button, Note } from "@web/ui";
import { status, updateCheck, updateInstall, updateProgress } from "./bridge";

const KEY = ["program-update"];
/** Looks at start and every six hours. Without internet nothing is shown; Settings says why. */
export const useUpdate = () => useQuery({ queryKey: KEY, queryFn: updateCheck, staleTime: 6 * 3600_000, refetchInterval: 6 * 3600_000, retry: false });

function useInstall() {
  const [busy, setBusy] = useState(false), [mb, setMb] = useState(0), [error, setError] = useState("");
  useEffect(() => { if (!busy) return; const t = setInterval(() => void updateProgress().then((n) => setMb(n / 1048576)), 400); return () => clearInterval(t); }, [busy]);
  const go = async (version: string) => { setBusy(true); setError(""); setMb(0); try { await updateInstall(version); } catch (e) { setError(String(e)); setBusy(false); } };
  return { busy, mb, error, go };
}
const Progress = ({ mb }: { mb: number }) => <span role="status">{mb ? `Loading, ${mb.toFixed(1)} MB…` : "Connecting to GitHub…"} Then the program closes, updates and opens again.</span>;

export function UpdateNotice() {
  const q = useUpdate(), i = useInstall(), [later, setLater] = useState("");
  if (!q.data || later === q.data.version) return null;
  return <div className="mb-4"><Note tone={i.error ? "error" : "ok"}><div className="flex flex-wrap items-center justify-between gap-3">{i.busy ? <Progress mb={i.mb} /> : <span><b>Version {q.data.version} of this program is available.</b> {i.error}</span>}
    {!i.busy && <span className="flex gap-2"><Button onClick={() => void i.go(q.data!.version)}>Update now</Button><Button kind="quiet" onClick={() => setLater(q.data!.version)}>Later</Button></span>}</div></Note></div>;
}

export function UpdateBox() {
  const q = useUpdate(), qc = useQueryClient(), i = useInstall(), st = useQuery({ queryKey: ["client-status"], queryFn: status, staleTime: 0 }), r = q.data;
  return (
    <section className="panel flex flex-col gap-3 p-4" aria-label="Program version"><h2>Program version</h2>
      <p>This program is <b>{st.data?.version}</b>.{r === null && !q.isFetching && " It is the newest version."}{r && <> Version <b>{r.version}</b> is on GitHub{r.published && `, published ${when(r.published)}`}.</>}</p>
      {r?.notes && <details><summary className="text-muted">What is new</summary><div className="mt-2 max-h-56 overflow-auto text-[13px] whitespace-pre-line">{r.notes.replace(/^#+\s*/gm, "")}</div></details>}
      {i.busy && <Note><Progress mb={i.mb} /></Note>}{(i.error || q.error) && !i.busy && <Note tone="error">{i.error || String(q.error)}</Note>}
      <div className="flex flex-wrap gap-2">{r && <Button kind="main" disabled={i.busy} onClick={() => void i.go(r.version)}>Update now</Button>}<Button disabled={q.isFetching || i.busy} onClick={() => void qc.invalidateQueries({ queryKey: KEY })}>{q.isFetching ? "Looking…" : "Look for a new version"}</Button></div>
      <p className="text-[13px] text-muted">The installer comes only from the project's releases on GitHub and is used only if its checksum is right. Your server address and sign-in are kept.</p>
    </section>
  );
}
