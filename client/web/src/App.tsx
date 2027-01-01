import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, ApiError, when, type Group, type User } from "./api";
import { AppCtx } from "./ctx";
import { Agent } from "./pages/Agent";
import { Assistant } from "./pages/Assistant";
import { ChangePassword, Login } from "./pages/Login";
import { Security, SetUpTwoFactor } from "./pages/Security";
import { ClientDetail, Clients } from "./pages/Clients";
import { Dashboard } from "./pages/Dashboard";
import { DeviceDetail, Devices } from "./pages/Devices";
import { AccountDetail, Accounts, OurAccount } from "./pages/Accounts";
import { Addressing, Incidents, Notes, Reminders, Secrets } from "./pages/Records";
import { Alerts } from "./pages/Alerts";
import { Failover } from "./pages/Failover";
import { Backup, Health, Settings } from "./pages/System";
import { Groups, History, Locations, Organizations, Users } from "./pages/Admin";
import { Certificates, CheckDetail, Checks, Logs, Schedule } from "./pages/Checks";
import { ImportPage } from "./pages/Import";
import { EventsPage, Monitoring } from "./pages/Monitoring";
import { TopologyPage } from "./pages/TopologyPage";
import { Voice } from "./pages/Voice";
import { Wireguard } from "./pages/Wireguard";
import { Button, Empty, ErrorNote, Loading, Note, Page } from "./ui";

const read = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const write = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } };

// [address, label, permission needed]
const NAV: [string, [string, string, string?][]][] = [
  ["Network", [["/", "Overview"], ["/alerts", "Alerts"], ["/failover", "Primary and backup"], ["/agent", "Agent"], ["/topology", "Topology"], ["/monitoring", "Live monitoring"], ["/events", "Event history"]]],
  ["Services", [["/checks", "Service checks"], ["/certificates", "Certificates"], ["/logs", "Device logs"], ["/schedule", "Collection schedule"]]],
  ["Teach", [["/voice", "By voice", "assistant.use"], ["/import", "From Excel", "records.write"]]],
  ["Inventory", [["/clients", "Customers and branches"], ["/organizations", "Organizations"], ["/devices", "Devices"], ["/mikrotik", "MikroTik"], ["/cisco", "Cisco"], ["/addressing", "LANs, VLANs, services"], ["/locations", "Locations"], ["/wireguard", "WireGuard"]]],
  ["Records", [["/incidents", "Incidents"], ["/reminders", "Reminders"], ["/notes", "Notes and documents"], ["/secrets", "Secrets", "secrets.use"], ["/history", "Change history"]]],
  ["Manage", [["/accounts", "Client accounts", "system.manage"], ["/account", "Our account", "client"], ["/groups", "Networks"], ["/users", "Staff users", "system.manage"], ["/settings", "Settings", "monitoring.manage"], ["/health", "Server health", "system.manage"], ["/backup", "Backup and restore", "system.manage"]]],
];

export function App() {
  const qc = useQueryClient(), nav = useNavigate(), loc = useLocation();
  const [open, setOpen] = useState(false);
  const [theme, setTheme] = useState(() => read("uplinko-theme") ?? (window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  const [gid, setGid] = useState<number>(() => Number(read("uplinko-group")) || 0);
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/auth/me"), retry: false, staleTime: 60_000 });
  const ready = !!me.data && !me.data.must_change_password && !me.data.must_set_two_factor;
  const groups = useQuery({ queryKey: ["groups"], queryFn: () => api<Group[]>("/groups"), enabled: ready });

  const pulse = useQuery({ queryKey: ["pulse"], queryFn: () => api<{ groups: Record<string, number>; monitor: { running: boolean; last_seen: string | null } }>("/alerts/count"), enabled: ready, refetchInterval: 20_000 });

  const notes = useQuery({ queryKey: ["reminder-notes"], queryFn: () => api<{ id: number; group_id: number; text: string }[]>("/reminder-notifications"), enabled: ready, refetchInterval: 60_000 });

  useEffect(() => { document.documentElement.dataset.theme = theme; write("uplinko-theme", theme); }, [theme]);
  useEffect(() => setOpen(false), [loc.pathname]);
  useEffect(() => {
    const out = () => { qc.clear(); qc.invalidateQueries({ queryKey: ["me"] }); };
    window.addEventListener("uplinko:signed-out", out);
    return () => window.removeEventListener("uplinko:signed-out", out);
  }, [qc]);

  const group = groups.data?.find((g) => g.id === gid) ?? groups.data?.[0] ?? null;
  const ctx = useMemo(() => me.data && { user: me.data, group, groups: groups.data ?? [], setGroup: (id: number) => { setGid(id); write("uplinko-group", String(id)); } }, [me.data, group, groups.data]);

  if (me.isPending) return <main className="p-8"><Loading /></main>;
  if (me.error && !(me.error instanceof ApiError && me.error.status === 401)) return <main className="mx-auto max-w-md p-8"><ErrorNote error={me.error} /><Button className="mt-3" onClick={() => me.refetch()}>Try again</Button></main>;
  if (!me.data || !ctx) return <Login onDone={(u) => qc.setQueryData(["me"], u)} />;
  if (me.data.must_change_password) return <ChangePassword forced onDone={() => qc.invalidateQueries({ queryKey: ["me"] })} />;
  if (me.data.must_set_two_factor) return <SetUpTwoFactor forced onDone={() => qc.invalidateQueries({ queryKey: ["me"] })} />;

  const role = me.data.role, perms = me.data.permissions, can = (need?: string) => !need || (need === "client" ? me.data.tenant_id !== null : perms.includes(need));
  const bell = notes.data?.length ?? 0;
  const signOut = async () => { await api("/auth/logout", { method: "POST" }).catch(() => undefined); qc.clear(); nav("/"); qc.invalidateQueries({ queryKey: ["me"] }); };

  return (
    <AppCtx.Provider value={ctx}>
      <div className="min-h-dvh md:grid md:grid-cols-[216px_minmax(0,1fr)]">
        <aside className="border-b border-line bg-surface md:sticky md:top-0 md:flex md:h-dvh md:flex-col md:overflow-y-auto md:border-r md:border-b-0">
          <div className="flex items-center justify-between px-4 py-3">
            <Link to="/" className="flex items-center gap-2.5 text-[16px] font-semibold"><img src="/favicon.svg" alt="" width="26" height="26" />Uplinko Agent</Link>
            <Button className="md:hidden" aria-expanded={open} onClick={() => setOpen(!open)}>Menu</Button>
          </div>
          <div className={`${open ? "block" : "hidden"} px-3 pb-4 md:flex md:flex-1 md:flex-col`}>
            <label className="mb-4 block px-1 text-[13px] text-muted">{me.data.tenant ?? "Network"}
              <select className="input mt-1 font-medium text-ink" value={group?.id ?? ""} onChange={(e) => { ctx.setGroup(Number(e.target.value)); if (/^\/(clients|devices|checks)\/\d+/.test(loc.pathname)) nav("/" + loc.pathname.split("/")[1]); }}>
                {!groups.data?.length && <option value="">No network yet</option>}
                {[...new Set(groups.data?.map((g) => g.tenant ?? ""))].sort().map((t) => {
                  const opts = groups.data!.filter((g) => (g.tenant ?? "") === t).map((g) => <option key={g.id} value={g.id}>{g.name}{pulse.data?.groups[g.id] ? ` (${pulse.data.groups[g.id]} new alerts)` : ""}</option>);
                  return t ? <optgroup key={t} label={t}>{opts}</optgroup> : <optgroup key="own" label={me.data.tenant ?? "Own networks"}>{opts}</optgroup>;
                })}
              </select>
            </label>
            <nav aria-label="Main">
              {NAV.map(([title, items]) => items.some((i) => can(i[2])) && (
                <div key={title} className="mb-3">
                  <p className="px-2 pb-0.5 text-[13px] text-muted">{title}</p>
                  {items.filter((i) => can(i[2])).map(([to, text]) => (
                    <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => `block rounded-md px-2 py-1.5 ${isActive ? "bg-sunken font-semibold" : "hover:bg-sunken"}`}>{text}{to === "/alerts" && !!pulse.data?.groups[group?.id ?? 0] && <span className="ml-2 rounded bg-down px-1.5 text-[12px] font-semibold text-surface">{pulse.data.groups[group!.id]}<span className="sr-only"> new</span></span>}{to === "/reminders" && bell > 0 && <span className="ml-2 rounded bg-ink px-1.5 text-[12px] font-semibold text-surface">{bell}<span className="sr-only"> due</span></span>}</NavLink>
                  ))}
                </div>
              ))}
            </nav>
            <div className="mt-auto border-t border-line pt-3 text-[13px]">
              <p className="px-2 pb-1"><span className="font-medium">{me.data.full_name || me.data.username}</span> <span className="text-muted">({me.data.tenant_id !== null ? "client" : role})</span></p>
              <NavLink to="/password" className="block rounded-md px-2 py-1 hover:bg-sunken">Sign-in and security</NavLink>
              <button className="block w-full rounded-md px-2 py-1 text-left hover:bg-sunken" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? "Light theme" : "Dark theme"}</button>
              <button className="block w-full rounded-md px-2 py-1 text-left hover:bg-sunken" onClick={signOut}>Sign out</button>
              <p className="px-2 pt-3 text-muted">Designed by DadaDevourer</p>
            </div>
          </div>
        </aside>
        <main className="min-w-0 px-4 py-6 md:px-8">
          {pulse.data && !pulse.data.monitor.running && <div className="mb-5"><Note tone="error">Monitoring is not running{pulse.data.monitor.last_seen ? ` since ${when(pulse.data.monitor.last_seen)}` : " yet"}, so every status here may be out of date. {role === "admin" ? <>On the server, run <code className="font-mono">sudo uplinko-agent status</code>.</> : "Tell the administrator."}</Note></div>}
          <Routes>
            <Route path="/password" element={<Security onDone={() => nav("/")} />} />
            <Route path="/groups" element={<Groups />} />
            {groups.isSuccess && <Route path="/agent" element={<Agent key={group?.id ?? 0} />} />}
            {role === "admin" && <Route path="/health" element={<Health />} />}
            {role === "admin" && <Route path="/backup" element={<Backup />} />}
            {role === "admin" && <Route path="/accounts" element={<Accounts />} />}
            {role === "admin" && <Route path="/accounts/:id" element={<AccountDetail />} />}
            {me.data.tenant_id !== null && <Route path="/account" element={<OurAccount />} />}
            <Route path="/users" element={role === "admin" ? <Users /> : <Navigate to="/" />} />
            {group ? (
              <Route key={group.id}>
                <Route path="/" element={<Dashboard />} /><Route path="/ask" element={<Assistant key={group.id} />} />
                <Route path="/clients" element={<Clients />} /><Route path="/clients/:id" element={<ClientDetail />} />
                <Route path="/topology" element={<TopologyPage key={group.id} />} /><Route path="/monitoring" element={<Monitoring />} />
                <Route path="/events" element={<EventsPage />} /><Route path="/alerts" element={<Alerts />} /><Route path="/failover" element={<Failover />} />
                <Route path="/organizations" element={<Organizations />} /><Route path="/addressing" element={<Addressing />} /><Route path="/notes" element={<Notes />} />
                <Route path="/incidents" element={<Incidents />} /><Route path="/reminders" element={<Reminders />} /><Route path="/secrets" element={<Secrets />} /><Route path="/settings" element={<Settings key={group.id} />} />
                <Route path="/mikrotik" element={<Devices key="m" view="mikrotik" />} /><Route path="/cisco" element={<Devices key="c" view="cisco" />} />
                <Route path="/voice" element={<Voice key={group.id} />} /><Route path="/import" element={<ImportPage key={group.id} />} />
                <Route path="/checks" element={<Checks />} /><Route path="/checks/:id" element={<CheckDetail />} /><Route path="/certificates" element={<Certificates key={group.id} />} /><Route path="/logs" element={<Logs key={group.id} />} /><Route path="/schedule" element={<Schedule />} />
                <Route path="/devices" element={<Devices />} /><Route path="/devices/:id" element={<DeviceDetail />} />
                <Route path="/locations" element={<Locations />} /><Route path="/wireguard" element={<Wireguard />} /><Route path="/history" element={<History />} />
                <Route path="*" element={<Page title="Page not found"><Link className="underline" to="/">Go to the overview</Link></Page>} />
              </Route>
            ) : (
              <Route path="*" element={groups.isPending ? <Loading /> : groups.error ? <ErrorNote error={groups.error} /> : (
                <Page title="Start here"><Empty action={role === "admin" && <div className="flex flex-wrap gap-2"><Button kind="main" onClick={() => nav("/accounts")}>Create a client account</Button><Button onClick={() => nav("/groups")}>Add an own network</Button></div>}>
                  {role === "admin" ? "A client account gives one client, such as Fiber Zone, its own sign-in and a workspace that no other client can see. Networks that your own team runs can be added without an account." : "No network is assigned to you yet. Ask an administrator."}</Empty></Page>)} />
            )}
          </Routes>
        </main>
      </div>
    </AppCtx.Provider>
  );
}
