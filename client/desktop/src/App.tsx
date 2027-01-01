import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, ApiError, when, type Group, type User } from "@web/api";
import { AppCtx } from "@web/ctx";
import { OurAccount } from "@web/pages/Accounts";
import { Groups, History, Locations, Organizations } from "@web/pages/Admin";
import { Agent } from "@web/pages/Agent";
import { Alerts } from "@web/pages/Alerts";
import { Assistant } from "@web/pages/Assistant";
import { Certificates, CheckDetail, Checks, Logs, Schedule } from "@web/pages/Checks";
import { ClientDetail, Clients } from "@web/pages/Clients";
import { DeviceDetail, Devices } from "@web/pages/Devices";
import { ImportPage } from "@web/pages/Import";
import { ChangePassword } from "@web/pages/Login";
import { Security, SetUpTwoFactor } from "@web/pages/Security";
import { EventsPage, Monitoring } from "@web/pages/Monitoring";
import { Addressing, Incidents, Notes, Reminders, Secrets } from "@web/pages/Records";
import { Voice } from "@web/pages/Voice";
import { Wireguard } from "@web/pages/Wireguard";
import { Button, Empty, ErrorNote, Loading, Note, Page } from "@web/ui";
import { AlertNotice } from "./AlertNotice";
import { disconnect, download, status } from "./bridge";
import { ConflictDialog } from "./Conflict";
import { Backups } from "./pages/Backups";
import { Connect } from "./pages/Connect";
import { Dashboard } from "./pages/Dashboard";
import { Documents } from "./pages/Documents";
import { Interfaces } from "./pages/Interfaces";
import { Map } from "./pages/Map";
import { Onboarding } from "./pages/Onboarding";
import { Settings } from "./pages/Settings";
import { SignIn } from "./pages/SignIn";
import { startSync, stopSync, syncNow, useSync } from "./sync";
import { UpdateNotice } from "./Update";
import { dropAll, resume, useUploads } from "./uploads";

const read = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const write = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* not important */ } };

type Tab = [string, string, string?];
// Section, its pages, and the permission that a page needs. The first page is the section's own address.
const NAV: [string, Tab[]][] = [
  ["Agent", [["/", "Agent"]]],
  ["Dashboard", [["/dashboard", "Dashboard"]]],
  ["Network sites", [["/sites", "Sites"], ["/clients", "Customers and paths"], ["/addressing", "LANs, VLANs, services"], ["/organizations", "Organizations"], ["/add", "Add information", "records.write"], ["/import", "From Excel or CSV", "records.write"]]],
  ["Devices", [["/devices", "Devices"]]],
  ["Interfaces", [["/interfaces", "Interfaces"]]],
  ["WireGuard", [["/wireguard", "WireGuard"]]],
  ["Topology", [["/topology", "Topology"]]],
  ["Backup intelligence", [["/backup", "Backup intelligence"]]],
  ["Teach", [["/voice", "Teach one path", "assistant.use"], ["/teach", "Teach from text and files", "assistant.use"]]],
  ["Monitoring", [["/monitoring", "Live"], ["/checks", "Service checks"], ["/certificates", "Certificates"], ["/events", "Event history"], ["/logs", "Device logs"], ["/schedule", "Schedule"]]],
  ["Alerts", [["/alerts", "Alerts"], ["/incidents", "Incidents"], ["/reminders", "Reminders"]]],
  ["Documents", [["/documents", "Documents"], ["/notes", "Notes and search"], ["/secrets", "Secrets", "secrets.use"]]],
  ["Settings", [["/settings", "Settings"], ["/groups", "Networks"], ["/history", "Change history"]]],
];
const under = (path: string, to: string) => (to === "/" ? path === "/" : path === to || path.startsWith(`${to}/`));

function SyncBadge() {
  const s = useSync(), wait = useUploads().filter((i) => i.state === "waiting" || i.state === "sending").length, [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 10_000); return () => clearInterval(t); }, []);
  const text = !s.online ? "Offline" : s.phase === "idle" ? "Connected" : s.phase === "retry" ? "Synchronisation failed" : s.last ? `Synchronised ${when(s.last.toISOString())}` : "Synchronising…";
  return <button className="block w-full rounded-md px-2 py-1 text-left hover:bg-sunken" title="Synchronise now" onClick={() => { void syncNow(); resume(); }}><span className={!s.online || s.phase === "retry" ? "font-medium text-down" : "text-muted"}>{text}</span>{wait > 0 && <span className="block text-stale">{wait === 1 ? "1 upload is" : `${wait} uploads are`} waiting</span>}</button>;
}

export function App() {
  const qc = useQueryClient(), nav = useNavigate(), loc = useLocation(), s = useSync();
  const [theme, setTheme] = useState(() => read("uplinko-theme") ?? (window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light")), [gid, setGid] = useState<number>(() => Number(read("uplinko-group")) || 0);
  const [notice, setNotice] = useState(""), [moving, setMoving] = useState(false), [fileNote, setFileNote] = useState<{ ok: boolean; text: string } | null>(null);
  const st = useQuery({ queryKey: ["client-status"], queryFn: status, staleTime: Infinity });
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/auth/me"), retry: false, staleTime: 60_000, enabled: !!st.data?.signed_in });
  const ready = !!me.data && !me.data.must_change_password && !me.data.must_set_two_factor, groups = useQuery({ queryKey: ["groups"], queryFn: () => api<Group[]>("/groups"), enabled: ready });
  const group = groups.data?.find((g) => g.id === gid) ?? groups.data?.[0] ?? null;
  const forget = () => { stopSync(); dropAll(); qc.clear(); void qc.invalidateQueries(); };

  useEffect(() => { document.documentElement.dataset.theme = theme; write("uplinko-theme", theme); }, [theme]);
  useEffect(() => { setFileNote(null); }, [loc.pathname]);
  useEffect(() => { if (ready && group) startSync(qc, group.id); else stopSync(); }, [qc, ready, group?.id]);
  useEffect(() => { if (ready) resume(); }, [ready]);
  useEffect(() => {
    // Uploads that wait stay in memory, so that they continue after the next sign-in of the same person.
    const out = () => { setNotice("Your session has ended. Sign in again to continue."); stopSync(); qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "client-status" }); void qc.invalidateQueries({ queryKey: ["client-status"] }); };
    window.addEventListener("uplinko:signed-out", out);
    return () => window.removeEventListener("uplinko:signed-out", out);
  }, [qc]);
  useEffect(() => {
    // Links to files work as in the browser client, but open the Windows save dialog.
    const click = (e: MouseEvent) => {
      const a = (e.target as HTMLElement).closest?.("a"), href = a?.getAttribute("href") ?? "";
      if (!a) return;
      if (href.startsWith("/api/")) { e.preventDefault(); void download(href.slice(4), href.includes("template") ? "uplinko-transmissions-template.xlsx" : a.textContent || "document").then((p) => p && setFileNote({ ok: true, text: `Saved as ${p}` }), (x) => setFileNote({ ok: false, text: String(x) })); }
      else if (/^[a-z]+:/i.test(href)) e.preventDefault(); // nothing in this window leads out of the program
    };
    document.addEventListener("click", click, true);
    return () => document.removeEventListener("click", click, true);
  }, []);
  const ctx = useMemo(() => me.data && { user: me.data, group, groups: groups.data ?? [], setGroup: (id: number) => { setGid(id); write("uplinko-group", String(id)); } }, [me.data, group, groups.data]);
  const changeServer = async () => { await disconnect(); forget(); setNotice(""); nav("/"); };

  if (st.isPending) return <main className="p-8"><Loading /></main>;
  if (!st.data) return <main className="mx-auto max-w-md p-8"><ErrorNote error={new Error(String(st.error))} /></main>;
  if (!st.data.url || moving) return <Connect initial={st.data.url ?? ""} onCancel={st.data.url ? () => setMoving(false) : undefined} onDone={() => { setMoving(false); forget(); }} />;
  if (me.error && !(me.error instanceof ApiError && me.error.status === 401)) {
    const cert = me.error.message.includes("certificate");
    return <main className="mx-auto flex min-h-dvh max-w-md flex-col justify-center gap-4 p-8"><h1>{cert ? "The certificate has changed" : "The server is not available"}</h1><ErrorNote error={me.error} /><p className="font-mono text-[13px] text-muted">{st.data.url}</p><div className="flex gap-2"><Button kind="main" disabled={me.isFetching} onClick={() => me.refetch()}>{me.isFetching ? "Trying…" : "Try again"}</Button><Button onClick={() => setMoving(true)}>{cert ? "Check the new certificate" : "Change server"}</Button></div></main>;
  }
  if (!st.data.signed_in || me.error) return <SignIn url={st.data.url} notice={notice} onChange={() => setMoving(true)} onDone={(u) => { const same = read("uplinko-user") === `${st.data!.url} ${u.id}`; if (!same) dropAll(); write("uplinko-user", `${st.data!.url} ${u.id}`); setNotice(""); qc.setQueryData(["me"], u); void qc.invalidateQueries({ queryKey: ["client-status"] }); }} />;
  if (!me.data || !ctx) return <main className="p-8"><Loading /></main>;
  if (me.data.must_change_password) return <ChangePassword forced onDone={() => qc.invalidateQueries({ queryKey: ["me"] })} />;
  if (me.data.must_set_two_factor) return <SetUpTwoFactor forced onDone={() => qc.invalidateQueries({ queryKey: ["me"] })} />;

  const user = me.data, can = (need?: string) => !need || user.permissions.includes(need);
  const nets = NAV.map(([title, tabs]) => [title, tabs.filter((t) => can(t[2]))] as [string, Tab[]]).filter(([, t]) => t.length);
  const place = loc.pathname === "/account" || loc.pathname === "/password" ? "/settings" : loc.pathname, here = nets.find(([, tabs]) => tabs.some(([to]) => under(place, to)));
  const signOut = async () => { await api("/auth/logout", { method: "POST" }).catch(() => undefined); forget(); setNotice(""); nav("/"); };
  const route = (path: string, el: ReactNode) => <Route key={path} path={path} element={el} />;
  return (
    <AppCtx.Provider value={ctx}>
      <div className="grid h-dvh grid-cols-[212px_minmax(0,1fr)]">
        <aside className="flex h-dvh flex-col overflow-y-auto border-r border-line bg-surface px-3 pb-3">
          <Link to="/" className="flex items-center gap-2.5 px-1 py-3 text-[15px] font-semibold"><img src="/favicon.svg" alt="" width="24" height="24" draggable={false} />Uplinko Agent</Link>
          <label className="mb-3 block px-1 text-[13px] text-muted">{user.tenant ?? "Network"}
            <select className="input mt-1 font-medium text-ink" value={group?.id ?? ""} onChange={(e) => { ctx.setGroup(Number(e.target.value)); const first = `/${loc.pathname.split("/")[1]}`; if (loc.pathname !== first) nav(first); }}>
              {!groups.data?.length && <option value="">No network yet</option>}{groups.data?.map((g) => <option key={g.id} value={g.id}>{user.tenant_id === null && g.tenant ? `${g.tenant}: ${g.name}` : g.name}</option>)}</select></label>
          <nav aria-label="Main" className="flex flex-col">{nets.map(([title, tabs]) => <NavLink key={title} to={tabs[0][0]} end={tabs[0][0] === "/"} aria-current={here?.[0] === title ? "page" : undefined} className={`rounded-md px-2 py-1.5 ${here?.[0] === title ? "bg-sunken font-semibold" : "hover:bg-sunken"}`}>{title}{title === "Alerts" && s.alerts + s.reminders > 0 && <span className="ml-2 rounded bg-down px-1.5 text-[12px] font-semibold text-surface">{s.alerts + s.reminders}<span className="sr-only"> open</span></span>}</NavLink>)}</nav>
          <div className="mt-auto border-t border-line pt-2 text-[13px]"><SyncBadge /><p className="px-2 pt-1 font-medium">{user.full_name || user.username}</p><button className="block w-full rounded-md px-2 py-1 text-left hover:bg-sunken" onClick={signOut}>Sign out</button></div>
        </aside>
        <main className="min-w-0 overflow-y-auto px-7 py-5" key={group?.id ?? 0}>
          {!s.online && <div className="mb-4"><Note tone="error">No connection to the server{s.since && ` since ${s.since.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`}. {s.last ? `You see the data of ${s.last.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}. ` : ""}Changes cannot be saved until it is back; uploads wait.</Note></div>}
          {s.tooOld && <div className="mb-4"><Note tone="warn">The server does not know the synchronisation that this program needs. Ask the administrator to upgrade it to 1.4.0 or newer.</Note></div>}
          <UpdateNotice />
          <AlertNotice open={(id) => { ctx.setGroup(id); nav("/alerts"); }} />
          {fileNote && <div className="mb-4"><Note tone={fileNote.ok ? "ok" : "error"}>{fileNote.text}</Note></div>}
          {here && here[1].length > 1 && <nav aria-label={here[0]} className="mb-5 flex flex-wrap gap-1 border-b border-line">{here[1].map(([to, t]) => <NavLink key={to} to={to} className={`-mb-px border-b-2 px-3 py-2 ${under(loc.pathname, to) ? "border-ink font-semibold" : "border-transparent text-muted hover:text-ink"}`}>{t}</NavLink>)}</nav>}
          <Routes>
            {route("/settings", <Settings theme={theme} setTheme={setTheme} onChange={changeServer} />)}{route("/password", <Security onDone={() => nav("/settings")} />)}{route("/groups", <Groups />)}
            {user.tenant_id !== null && route("/account", <OurAccount />)}
            {groups.isSuccess && route("/", <Agent />)}
            {group ? [
              route("/dashboard", <Dashboard />), route("/sites", <Locations />), route("/clients", <Clients />), route("/clients/:id", <ClientDetail />), route("/addressing", <Addressing />), route("/organizations", <Organizations />),
              route("/add", <Onboarding />), route("/teach", <Onboarding />), route("/import", <ImportPage />), route("/devices", <Devices />), route("/devices/:id", <DeviceDetail />), route("/interfaces", <Interfaces />), route("/wireguard", <Wireguard />),
              route("/topology", <Map />), route("/backup", <Backups />), route("/ask", <Assistant />), route("/voice", <Voice />), route("/monitoring", <Monitoring />), route("/checks", <Checks />), route("/checks/:id", <CheckDetail />),
              route("/certificates", <Certificates />), route("/events", <EventsPage />), route("/logs", <Logs />), route("/schedule", <Schedule />), route("/alerts", <Alerts />), route("/incidents", <Incidents />), route("/reminders", <Reminders />),
              route("/documents", <Documents />), route("/notes", <Notes />), route("/secrets", <Secrets />), route("/history", <History />), route("*", <Page title="Page not found"><Link className="underline" to="/">Go to the agent</Link></Page>),
            ] : route("*", groups.isPending ? <Loading /> : groups.error ? <ErrorNote error={groups.error} /> : <Page title="No network yet"><Empty action={<Button kind="main" onClick={() => nav("/")}>Go to the agent</Button>}>Tell the agent about your first device. It creates the network and the records itself.</Empty></Page>)}
          </Routes>
        </main>
      </div>
      <ConflictDialog />
    </AppCtx.Provider>
  );
}
