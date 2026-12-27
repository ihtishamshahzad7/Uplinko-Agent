from ..base import ConnectorError, Facts, Interface, Neighbor, Route, Target, parse_vlan_list
from .protocol import RouterOSClient

COUNTERS = {"rx-byte": "rx_bytes", "tx-byte": "tx_bytes", "rx-error": "rx_errors", "tx-error": "tx_errors", "rx-drop": "rx_drops",
            "tx-drop": "tx_drops", "link-downs": "link_downs"}
MAX_ARP = 2000


def _b(v: str | None) -> bool | None:
    return None if v is None else v in ("true", "yes")


def _rows(c: RouterOSClient, facts: Facts, label: str, cmd: str, *words: str) -> list[dict[str, str]]:
    try:
        return c.query(cmd, *words)
    except ConnectorError as e:
        if "closed" in str(e) or "connection failed" in str(e):
            raise
        facts.warnings.append(f"{label}: {e}")  # e.g. feature missing on this RouterOS version
        return []


def collect(target: Target, tls: bool, full: bool = True) -> Facts:
    with RouterOSClient(target, tls) as c:
        f = Facts(fingerprint=c.fingerprint, full=full)
        for r in _rows(c, f, "identity", "/system/identity/print"):
            f.identity = r.get("name", "")
        for r in _rows(c, f, "resources", "/system/resource/print"):
            f.model, f.os_version, f.uptime = r.get("board-name", ""), r.get("version", ""), r.get("uptime", "")
            if r.get("cpu-load", "").isdigit():
                f.cpu_load = float(r["cpu-load"])
            if r.get("total-memory", "").isdigit() and int(r["total-memory"]):
                f.memory_used_pct = round(100 * (1 - int(r.get("free-memory", 0)) / int(r["total-memory"])), 1)

        # Dynamic interfaces are skipped: a BNG can carry thousands of <pppoe-...> sessions.
        by_name: dict[str, Interface] = {}
        for r in _rows(c, f, "interfaces", "/interface/print",
                       "=.proplist=name,type,comment,mac-address,running,disabled,dynamic," + ",".join(COUNTERS), "?dynamic=false"):
            if r.get("dynamic") == "true" or not r.get("name"):
                continue
            disabled = _b(r.get("disabled"))
            by_name[r["name"]] = Interface(
                name=r["name"], kind=r.get("type", ""), description=r.get("comment", ""), mac=r.get("mac-address", ""),
                admin_up=None if disabled is None else not disabled, oper_up=_b(r.get("running")), counters={v: int(r[k]) for k, v in COUNTERS.items() if r.get(k, "").isdigit()})
        f.interfaces = list(by_name.values())
        if not full:
            return f

        for r in _rows(c, f, "VLAN interfaces", "/interface/vlan/print", "=.proplist=name,vlan-id,interface"):
            if r.get("vlan-id", "").isdigit():
                vid = int(r["vlan-id"])
                f.vlans[vid] = r.get("name", "")
                for n in (r.get("name"), r.get("interface")):
                    if n in by_name and vid not in by_name[n].vlans:
                        by_name[n].vlans.append(vid)
        for r in _rows(c, f, "bridge VLANs", "/interface/bridge/vlan/print",
                       "=.proplist=vlan-ids,tagged,untagged,current-tagged,current-untagged"):
            vids = parse_vlan_list(r.get("vlan-ids", ""))
            for v in vids:
                f.vlans.setdefault(v, "")
            ports = {p for k in ("tagged", "untagged", "current-tagged", "current-untagged") for p in r.get(k, "").split(",")}
            for p in ports & by_name.keys():
                by_name[p].vlans = sorted({*by_name[p].vlans, *vids})
        for r in _rows(c, f, "addresses", "/ip/address/print", "=.proplist=address,interface,dynamic", "?dynamic=false"):
            if r.get("address"):
                f.addresses.append((r.get("interface", ""), r["address"]))
        for r in _rows(c, f, "bridges", "/interface/bridge/print", "=.proplist=name,running,vlan-filtering,protocol-mode"):
            f.bridges.append({"name": r.get("name", ""), "running": r.get("running", ""), "vlan_filtering": r.get("vlan-filtering", ""),
                              "protocol": r.get("protocol-mode", "")})
        try:
            n = c.count("/ip/arp/print")
            if n > MAX_ARP:
                f.warnings.append(f"ARP table not read: {n} entries, limit {MAX_ARP}")
            else:
                f.arp = [{"address": r.get("address", ""), "mac": r.get("mac-address", ""), "interface": r.get("interface", "")}
                         for r in _rows(c, f, "ARP", "/ip/arp/print", "=.proplist=address,mac-address,interface")]
        except ConnectorError as e:
            f.warnings.append(f"ARP: {e}")
        # Client LANs may be learned by OSPF or BGP, so each one is looked up exactly, whatever its protocol.
        for prefix in target.prefixes:
            try:
                rows = c.query("/ip/route/print", "=.proplist=dst-address,gateway,active", f"?dst-address={prefix}")
                active = next((r for r in rows if r.get("dst-address") == prefix and _b(r.get("active", "false"))), None)
                f.route_checks[prefix] = (active.get("gateway") or "active") if active else None
            except ConnectorError as e:
                f.warnings.append(f"route {prefix}: {e}")
        # Only static, connected and default routes; the full table of a BGP router is never requested.
        seen = set()
        for proto, q in (("static", "?static=true"), ("connected", "?connect=true"), ("default", "?dst-address=0.0.0.0/0")):
            for r in _rows(c, f, f"{proto} routes", "/ip/route/print",
                           "=.proplist=dst-address,gateway,active,dynamic", q)[:2000]:
                key = (r.get("dst-address", ""), r.get("gateway", ""))
                if key[0] and key not in seen:
                    seen.add(key)
                    f.routes.append(Route(*key, protocol=proto, active=_b(r.get("active", "false"))))
        for r in _rows(c, f, "neighbours", "/ip/neighbor/print",
                       "=.proplist=interface,identity,interface-name,address,platform,board")[:500]:
            if r.get("identity"):
                f.neighbors.append(Neighbor(r.get("interface", "").split(",")[0], r["identity"], r.get("interface-name", ""),
                                            r.get("address", ""), r.get("platform") or r.get("board", ""), "mndp"))
        return f


def ping_from_router(target: Target, tls: bool, address: str) -> tuple[int, int]:
    """Ping from the router. Returns (sent, received). Needs the 'test' policy on the API user's group."""
    with RouterOSClient(target, tls) as c:
        rows = c.query("/ping", f"=address={address}", "=count=3")
        last = rows[-1] if rows else {}
        return int(last.get("sent", 0) or 0), int(last.get("received", 0) or 0)
