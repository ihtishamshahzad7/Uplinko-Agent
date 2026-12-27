import { useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { ApiError, type Issue } from "./api";

export function Button({ kind = "plain", className = "", ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: "main" | "plain" | "danger" | "quiet" }) {
  const look = {
    main: "bg-ink text-surface border-ink hover:opacity-90",
    plain: "bg-surface border-line hover:bg-sunken",
    danger: "bg-surface border-down text-down hover:bg-down-bg",
    quiet: "border-transparent text-muted hover:text-ink hover:bg-sunken",
  }[kind];
  return <button type="button" {...p} className={`inline-flex min-h-9 items-center justify-center gap-2 rounded-md border px-3 py-1.5 font-medium whitespace-nowrap ${look} ${className}`} />;
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="font-medium">{label}</label>
      {children(id)}
      {hint && <p className="text-[13px] text-muted">{hint}</p>}
    </div>
  );
}

const STATE_TEXT: Record<string, string> = { HEALTHY: "Healthy", DEGRADED: "Degraded", DOWN: "Down", UNKNOWN: "Unknown", STALE: "Stale", LEARNED: "Learned", UNVERIFIED: "Unverified", VERIFIED: "Verified" };
const STATE_COLOR: Record<string, string> = { HEALTHY: "text-live", DEGRADED: "text-degraded", DOWN: "text-down", STALE: "text-stale", VERIFIED: "text-live" };

/** Shape carries the state as well as colour, so it reads without colour vision. */
export function State({ value }: { value: string }) {
  const c = STATE_COLOR[value] ?? "text-unknown";
  return (
    <span className={`inline-flex items-center gap-1.5 font-medium whitespace-nowrap ${c}`}>
      <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
        {value === "HEALTHY" && <circle cx="5" cy="5" r="4.5" fill="currentColor" />}
        {value === "DOWN" && <path d="M1.5 1.5l7 7m0-7l-7 7" stroke="currentColor" strokeWidth="2.4" />}
        {value === "VERIFIED" && <path d="M1 5.5L4 8.5 9 2" stroke="currentColor" strokeWidth="2.2" fill="none" />}
        {value === "DEGRADED" && <path d="M5 .8l4.6 8.4H.4z" fill="currentColor" />}
        {!["HEALTHY", "DOWN", "VERIFIED", "DEGRADED"].includes(value) && <circle cx="5" cy="5" r="3.7" fill="none" stroke="currentColor" strokeWidth="1.8" strokeDasharray={value === "STALE" || value === "UNVERIFIED" ? "2.5 2" : undefined} />}
      </svg>
      {STATE_TEXT[value] ?? value}
    </span>
  );
}

const SEV = { critical: "bg-down text-surface", major: "border border-down text-down", minor: "border border-line text-muted" } as Record<string, string>;
export function Severity({ value }: { value: string }) {
  return <span className={`inline-block rounded px-1.5 text-[13px] font-medium ${SEV[value] ?? ""}`}>{value[0].toUpperCase() + value.slice(1)}</span>;
}

export function PathTag({ kind }: { kind: "primary" | "backup" }) {
  return (
    <span className={`inline-flex items-center gap-2 font-medium ${kind === "primary" ? "text-primary" : "text-backup"}`}>
      <svg width="22" height="6" aria-hidden="true"><path d="M0 3h22" stroke="currentColor" strokeWidth="3" strokeDasharray={kind === "backup" ? "6 3" : undefined} /></svg>
      {kind === "primary" ? "Primary" : "Backup"}
    </span>
  );
}

export function Note({ tone = "info", children }: { tone?: "info" | "error" | "warn" | "ok"; children: ReactNode }) {
  const look = { info: "bg-sunken", error: "bg-down-bg text-down", warn: "bg-warn-bg", ok: "bg-ok-bg" }[tone];
  return <div role={tone === "error" ? "alert" : undefined} className={`rounded-md px-3 py-2 ${look}`}>{children}</div>;
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  const e = error as ApiError;
  return (
    <Note tone="error">
      {e.message}
      {!!e.issues?.length && <ul className="mt-1 list-disc pl-5">{e.issues.map((i, n) => <li key={n}>{i.message}{i.options.length ? ` (${i.options.join(", ")})` : ""}</li>)}</ul>}
    </Note>
  );
}

export function IssueList({ issues }: { issues: Issue[] }) {
  if (!issues.length) return <Note tone="ok">All fields are complete and consistent.</Note>;
  const order = { error: 0, question: 1, warning: 2 };
  const name = { error: "Fix", question: "Decide", warning: "Check" };
  return (
    <ul className="panel divide-y divide-line">
      {[...issues].sort((a, b) => order[a.level] - order[b.level]).map((i, n) => (
        <li key={n} className="flex gap-3 px-3 py-2">
          <span className={`w-14 shrink-0 font-medium ${i.level === "warning" ? "text-stale" : "text-down"}`}>{name[i.level]}</span>
          <span>{i.message}{i.options.length > 0 && <span className="text-muted"> ({i.options.join(", ")})</span>}</span>
        </li>
      ))}
    </ul>
  );
}

export function Page({ title, intro, actions, children }: { title: string; intro?: string; actions?: ReactNode; children: ReactNode }) {
  useEffect(() => { document.title = `${title} | Uplinko Agent`; }, [title]);
  return (
    <div className="flex flex-col gap-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div><h1>{title}</h1>{intro && <p className="mt-1 max-w-[70ch] text-muted">{intro}</p>}</div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </header>
      {children}
    </div>
  );
}

export function Empty({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return <div className="panel flex flex-col items-start gap-3 px-5 py-6"><p className="max-w-[60ch] text-muted">{children}</p>{action}</div>;
}

export function Loading() { return <p className="text-muted" role="status">Loading…</p>; }

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { const d = ref.current; if (d && !d.open) d.showModal?.(); }, []);
  return (
    <dialog ref={ref} onCancel={(e) => { e.preventDefault(); onClose(); }} aria-label={title}
      className={`m-auto max-h-[92dvh] w-[calc(100vw-24px)] overflow-auto rounded-lg border border-line bg-surface p-5 text-ink backdrop:bg-black/45 ${wide ? "max-w-5xl" : "max-w-lg"}`}>
      <div className="mb-4 flex items-center justify-between gap-3"><h2>{title}</h2><Button kind="quiet" onClick={onClose} aria-label="Close">Close</Button></div>
      {children}
    </dialog>
  );
}

export function Confirm({ title, text, action, onYes, onClose }: { title: string; text: string; action: string; onYes: () => Promise<unknown>; onClose: () => void }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState<unknown>();
  return (
    <Modal title={title} onClose={onClose}>
      <div className="flex flex-col gap-4">
        <p>{text}</p><ErrorNote error={error} />
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>Keep</Button>
          <Button kind="danger" disabled={busy} onClick={async () => { setBusy(true); try { await onYes(); onClose(); } catch (e) { setError(e); setBusy(false); } }}>{action}</Button>
        </div>
      </div>
    </Modal>
  );
}

export function Scroll({ children }: { children: ReactNode }) { return <div className="panel relative overflow-x-auto">{children}</div>; }
