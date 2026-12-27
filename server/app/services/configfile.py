"""Reads device exports (RouterOS export, Cisco and Huawei running configuration) and WireGuard files.

Only names, addresses, VLANs, descriptions and routes are taken. Passwords, keys and communities never leave this module."""
import ipaddress
import re

TAGS = (r"(?:switchport (?:access vlan|trunk allowed vlan(?: add)?)|port (?:default vlan|trunk allow-pass vlan)"
        r"|encapsulation dot1q|dot1q termination vid)")


def kind_of(text: str) -> str:
    if re.search(r"(?m)^\s*\[Interface\]\s*$", text):
        return "wireguard"
    if re.search(r"(?m)^/(interface|ip address|system identity)\b", text):
        return "routeros"
    if re.search(r"(?m)^\s*sysname \S+", text):
        return "huawei"
    if re.search(r"(?m)^hostname \S+", text) and re.search(r"(?m)^interface \S+", text):
        return "cisco"
    return ""


def _pairs(line: str) -> dict[str, str]:
    return {k: (q if q is not None and q != "" else v or "") for k, q, v in re.findall(r'([a-z][a-z0-9-]*)=(?:"((?:[^"\\]|\\.)*)"|(\S*))', line)}


def _vlans(text: str, sep: str = "-") -> list[int]:
    out: set[int] = set()
    for a, b in re.findall(r"(\d+)(?:\s*" + (r"to" if sep == "to" else "-") + r"\s*(\d+))?", text):
        lo, hi = int(a), int(b or a)
        if 1 <= lo <= hi <= 4094:
            out |= set(range(lo, hi + 1))
    return sorted(out)[:200]


def _blank(vendor: str, kind: str) -> dict:
    return {"name": "", "vendor": vendor, "device_type": kind, "site": "", "mgmt_address": "", "interfaces": {}, "vlans": {}}


def _iface(d: dict, name: str) -> dict:
    return d["interfaces"].setdefault(name, {"name": name[:120], "description": "", "addresses": [], "vlans": []})


def routeros(text: str) -> dict:
    d, at = _blank("mikrotik", "router"), ""
    for line in re.sub(r"\\\r?\n\s*", "", text).splitlines():
        line = line.strip()
        if line.startswith("/"):
            m = re.match(r"(/[a-z0-9 /-]+?)(?:\s+(?=(?:add|set)\b)|$)", line)
            at, line = (m[1].strip(), line[m.end():]) if m else (line, "")
        v = _pairs(line)
        if at == "/system identity" and v.get("name"):
            d["name"] = v["name"]
        elif at == "/interface vlan" and v.get("name") and v.get("vlan-id", "").isdigit():
            _iface(d, v["name"]).update(description=v.get("comment", "")[:255], vlans=_vlans(v["vlan-id"]))
            d["vlans"].setdefault(int(v["vlan-id"]), v["name"])
        elif at.startswith("/interface ") and line.startswith("set") and (m := re.search(r"default-name=([^\s\]]+)", line)):
            _iface(d, v.get("name") or m[1])["description"] = v.get("comment", "")[:255]
        elif at in ("/interface bridge", "/interface bonding", "/interface wireguard", "/interface sfp") and line.startswith("add") and v.get("name"):
            _iface(d, v["name"])["description"] = v.get("comment", "")[:255]
        elif at == "/ip address" and v.get("address") and v.get("interface") and v.get("disabled") != "yes":
            _iface(d, v["interface"])["addresses"].append(v["address"])
        elif at == "/interface bridge vlan" and v.get("vlan-ids"):
            for x in _vlans(v["vlan-ids"]):
                d["vlans"].setdefault(x, "")
    return d


def ios(text: str, vendor: str) -> dict:
    d, cur, vlan = _blank("cisco_ios" if vendor == "cisco" else "huawei_vrp", "switch"), None, None
    for raw in text.splitlines():
        line = raw.strip()
        if not raw.startswith((" ", "\t")) or line.startswith(("interface ", "vlan ")):
            cur = vlan = None
        if m := re.match(r"(?:hostname|sysname) (\S+)$", line):
            d["name"] = m[1]
        elif m := re.match(r"interface (\S+(?: \d\S*)?)$", line):
            if m[1].lower() not in ("null0",):
                cur = _iface(d, m[1].replace(" ", ""))
                if v := re.match(r"vlan(?:if)?(\d+)$", m[1].replace(" ", ""), re.I):
                    cur["vlans"] = _vlans(v[1])
                    d["vlans"].setdefault(int(v[1]), "")
        elif m := re.match(r"vlan (?:batch )?([\d ,\-to]+)$", line):
            ids = _vlans(m[1], "to" if vendor == "huawei" else "-")
            vlan = ids[0] if len(ids) == 1 else None
            for x in ids:
                d["vlans"].setdefault(x, "")
        elif vlan and (m := re.match(r"(?:name|description) (.+)$", line)):
            d["vlans"][vlan] = m[1][:120]
        elif cur is not None:
            if m := re.match(r"description (.+)$", line):
                cur["description"] = m[1][:255]
            elif m := re.match(r"ip address (\d+\.\d+\.\d+\.\d+) (\d+\.\d+\.\d+\.\d+|\d{1,2})( secondary| sub)?$", line):
                try:
                    cur["addresses"].append(str(ipaddress.ip_interface(f"{m[1]}/{m[2]}")))
                except ValueError:
                    pass
            elif m := re.match(TAGS + r" ([\d ,\-to]+)", line, re.I):
                cur["vlans"] = sorted({*cur["vlans"], *_vlans(m[1], "to" if vendor == "huawei" else "-")})[:200]
    if any(i["addresses"] and not re.match(r"vlan", i["name"], re.I) for i in d["interfaces"].values()):
        d["device_type"] = "router"
    return d


def read(text: str) -> dict | None:
    """One device, or None if the text is not a known configuration."""
    k = kind_of(text)
    if k not in ("routeros", "cisco", "huawei"):
        return None
    d = routeros(text) if k == "routeros" else ios(text, k)
    d["interfaces"] = [i for i in d["interfaces"].values() if i["addresses"] or i["vlans"] or i["description"] or len(d["interfaces"]) <= 64][:300]
    d["vlans"] = [{"vid": v, "name": n[:120]} for v, n in sorted(d["vlans"].items())][:500]
    d["name"] = d["name"][:120]
    return d
