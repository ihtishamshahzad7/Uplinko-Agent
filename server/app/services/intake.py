"""Understands an instruction by rules, without the language model and without the database.

What it reads: devices with address and access, connections, backups, VLANs, networks, WireGuard files, and what is asked for. The text it gets
holds [removed-1] in place of each password. Whatever it cannot place is returned as "rest", so that nothing the person said is lost."""
import ipaddress
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from ..transmission.drafts import norm

IP = re.compile(r"(?<![\d./-])(\d{1,3}(?:\.\d{1,3}){3})(?:/(\d{1,2}))?(?::(\d{2,5}))?(?![\d/]|\.\d)")
MARKER = re.compile(r"\[removed-(\d+)\]")
VENDORS = [("huawei_olt", r"huawei\b.*\bolt\b|\bolt\b.*\bhuawei\b|\bma5[68]\d\d"), ("vsol_olt", r"\bv-?sol\b"), ("cisco_nxos", r"\bnexus\b|\bnx-?os\b"), ("cisco_xe", r"\bios-?xe\b|\bcatalyst 9\d\d\d"),
           ("cisco_ios", r"\bcisco\b"), ("huawei_vrp", r"\bhuawei\b"), ("mikrotik", r"\bmikrotik\b|\brouter ?os\b|\b(?:ccr|crs|rb)[\d-]\w*|\bchr\b")]
TYPES = [("olt", r"\bolts?\b"), ("switch", r"\bswitch(?:es)?\b|\bcrs\d"), ("router", r"\brouters?\b|\bbng\b|\bccr\d?")]
BRAND = {"mikrotik", "cisco", "huawei", "vsol", "v-sol", "routeros"}
KIND = {"router", "switch", "olt", "device", "server", "firewall", "onu", "ont", "ups", "camera", "nvr", "ap", "radio", "host", "machine", "pc", "printer", "box", "node"}
OTHER_TYPES = re.compile(r"\b(server|firewall|onu|ont|ups|camera|nvr|access point|radio|printer)\b", re.I)
LEAD = {"add", "store", "save", "register", "record", "monitor", "watch", "please", "pls", "kindly", "my", "our", "the", "a", "an", "new", "this", "that", "also", "and", "aur", "here", "is", "are", "have", "has",
        "i", "we", "it", "to", "another", "one", "following", "details", "detail", "of", "for", "keep", "check", "collect", "from", "connect", "start", "monitoring", "ip", "address", "management", "mgmt", "local",
        "access", "with", "at", "on", "in", "name", "named", "called", "update", "change", "set", "correct", "now", "ye", "yeh", "mera", "meri", "hamara", "there", "ok", "okay", "remember", "note", "down", "information", "info", "about"}
TAIL = re.compile(r"(?:[\s,:=\-–(]|\b(?:management|mgmt|ip|address|addr|at|is|on|has|have|with|the|its|it's|now|ka|ki|ke|hai|host|changed|to|moved|using|via|as|under|and)\b)+$", re.I)
PLAINWORDS = {"no", "not", "it", "that", "this", "the", "a", "an", "my", "our", "all", "any", "each", "every", "local", "whole", "entire", "same", "new", "which", "what", "network", "on", "in", "of", "for", "and", "your", "collect", "check", "show"}


@dataclass
class Dev:
    name: str = ""
    auto_name: bool = False          # nobody said a name; after the first reading the device's own name is used
    vendor: str = ""
    device_type: str = ""
    other_type: str = ""
    address: str = ""
    method: str = ""
    assumed_method: bool = False
    port: int | None = None
    username: str = ""
    secret: int | None = None        # number of the marker
    privacy: int | None = None
    options: dict[str, str] = field(default_factory=dict)
    extra: list[tuple[str, str, int]] = field(default_factory=list)   # further logins: (what, user, marker)
    site: str = ""
    text: str = ""


@dataclass
class Link:
    a: str
    a_port: str
    b: str
    b_port: str
    kind: str = "link"
    text: str = ""


@dataclass
class Read:
    kind: str = "store"              # question, collect, store, monitor, unmonitor, refuse, help, note
    network: str = ""
    new_network: bool = False
    devices: list[Dev] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    vlans: list[tuple[int, str]] = field(default_factory=list)
    lans: list[tuple[str, str]] = field(default_factory=list)
    wireguard: str = ""
    names: list[str] = field(default_factory=list)   # known devices that are mentioned
    types: set[str] = field(default_factory=set)
    wants: set[str] = field(default_factory=set)
    collect: bool = False
    rest: list[str] = field(default_factory=list)
    unplaced: list[int] = field(default_factory=list)  # passwords without an owner
    shared: bool = False
    rename: tuple[str, str] = ("", "")


# ---------------------------------------------------------------- names
def mentions(text: str, known: Iterable[str]) -> list[tuple[int, int, str]]:
    """Known names that occur in the text, the longest first, as (start, end, name). 'core r1' finds 'Core-R1', but 'SW-1' is not found in 'SW-10'."""
    tokens = [(m.start(), m.end()) for m in re.finditer(r"[^\W_]+(?:[-_.][^\W_]+)*", text)]
    index: dict[str, str] = {}
    for n in known:
        if len(norm(n)) > 1:
            index.setdefault(norm(n), n)
    out: list[tuple[int, int, str]] = []
    for size in range(min(8, len(tokens)), 0, -1):
        for i in range(len(tokens) - size + 1):
            a, b = tokens[i][0], tokens[i + size - 1][1]
            if (hit := index.get(norm(text[a:b]))) and not any(a < y and x < b for x, y, _ in out) and not re.search(r"[,;\n]", text[a:b]):
                out.append((a, b, hit))
    return sorted(out)


def _codelike(w: str) -> bool:
    return bool(re.search(r"\d", w) or re.search(r"[A-Za-z][-_][A-Za-z\d]", w) or (len(w) > 1 and w.isupper() and w.lower() not in KIND and w.lower() not in {"ip", "api", "ssh", "snmp"}))


def _name(seg: str, start: int, end: int, known: Iterable[str]) -> str:
    before = [m for m in mentions(seg[:start], known)]
    if hits := before or mentions(seg[end:], known):
        return hits[-1][2] if before else hits[0][2]
    if m := re.search(r"\b(?:named|called|hostname|identity|name)\b(?:\s+is|\s*[:=])?\s+[\"“']?([\w.\-]+)", seg, re.I):
        if m[1].lower() not in LEAD | KIND | BRAND:
            return m[1].strip(".-")
    if m := re.search(r"[\"“']([^\"”'\n]{2,60})[\"”']", seg):
        return m[1].strip()
    for part in (seg[:start], *([re.split(r"\bwith\b|\b(?:user|login|password|snmp|api|ssh|community|port)\b|[,;(]", seg[end:], flags=re.I)[0]] if not seg[:start].strip(" ,:-") else [])):
        part = TAIL.sub("", part)
        chunks = [c for c in re.split(r"[,:(]|\s[-–]\s", part) if c.strip()]
        for c in reversed(chunks):
            words = [w.strip("\"'“”.") for w in c.split()]
            while words and words[0].lower() in LEAD:
                words.pop(0)
            words = [w for w in words if w and w.lower() not in BRAND]
            if not words or len(words) > 7:
                continue
            code = [w for w in words if _codelike(w)]
            if code:
                i, j = words.index(code[0]), len(words) - words[::-1].index(code[-1])
                while i > 0 and words[i - 1][:1].isupper() and words[i - 1].lower() not in KIND | LEAD:
                    i -= 1
                return " ".join(words[i:j])[:120]
            if all(w.lower() in KIND for w in words):
                continue
            if len(words) <= 4:
                return " ".join(words)[:120]
    return ""


# ---------------------------------------------------------------- devices
def _segments(text: str) -> list[str]:
    out = []
    for line in re.split(r"\n|;|(?<=[.!?])\s+(?=[A-Z\"\[])", text):
        line = line.strip(" \t-•*")
        if len(IP.findall(line)) > 1:
            out += _split(line)
        elif line:
            out.append(line)
    return out


def _split(line: str) -> list[str]:
    parts: list[str] = []
    for c in re.split(r"\s*,\s*(?:and\s+)?|\s+(?:and|aur|&)\s+", line):
        if IP.search(c) or not parts:
            parts.append(c)
        else:
            parts[-1] += ", " + c
    out: list[str] = []
    for p in parts:   # "MikroTik R1, IP 1.2.3.4, user x, Cisco S1, IP ...": a name just before an address belongs to that address
        m = IP.search(p)
        if out and m and not IP.search(out[-1]) and not MARKER.search(out[-1]):
            p = f"{out.pop()}, {p}"
        elif out and m and not TAIL.sub("", p[:m.start()]).strip():
            head, _, last = out[-1].rpartition(", ")
            if head and not MARKER.search(last) and not IP.search(last) and (_codelike(last.split()[-1]) or any(re.search(r, last, re.I) for _, r in VENDORS + TYPES)):
                out[-1], p = head, f"{last}, {p}"
        out.append(p)
    return out


def _first(rules: list[tuple[str, str]], text: str) -> str:
    return next((k for k, r in rules if re.search(r, text, re.I)), "")


def _role(text: str, at: int) -> str:
    before = text[max(0, at - 45):at].lower()
    before = MARKER.split(before)[-1]
    if re.search(r"\bpriv", before):
        return "privacy"
    if "community" in before or re.search(r"\bsnmp\s*(?:v?(?:1|2c?))?\s*(?:is|=|:)?\s*$", before):
        return "community"
    return "auth" if re.search(r"\bauth", before) else "password"


def access(seg: str, d: Dev) -> None:
    """Access method, user, port and which password is which."""
    low, seen = seg.lower(), []
    for m, r in (("api-ssl", r"\bapi[- ]ssl\b"), ("api", r"\bapi\b(?![- ]ssl)|\bwinbox\b"), ("ssh", r"\bssh\b"), ("telnet", r"\btelnet\b"), ("snmpv3", r"\bsnmp\s*v?3\b"), ("snmpv1", r"\bsnmp\s*v1\b"),
                 ("snmp", r"\bsnmp\b(?!\s*v?[13]\b)|\bcommunity\b"), ("ping", r"\bping\b|\bicmp\b")):
        if re.search(r, low):
            seen.append(m)
    roles: dict[str, int] = {}
    for m in MARKER.finditer(seg):
        roles.setdefault(_role(seg, m.start()), int(m[1]))
    user = ""
    if m := re.search(r"([\w.@\\-]+)\s*/\s*\[removed-\d+\]", seg):
        user = m[1]
    elif m := re.search(r"\b(?:user(?:name)?|login|account)\b\s*(?:name\b)?\s*(?:is\b|=|:)?\s*(?!(?:password|pass|pwd|is|and|with|for|details?|user(?:name)?)\b|\[)([\w.@\\-]+)", seg, re.I):
        user = m[1].rstrip(".")
    if p := re.search(r"\bport\s*(?:is|=|:|number)?\s*(\d{2,5})\b", low):
        d.port = int(p[1]) if 1 <= int(p[1]) <= 65535 else None
    login, comm = roles.get("password"), roles.get("community")
    v = d.vendor
    if "snmpv3" in seen:
        auth = roles.get("auth", login)
        if auth is not None:
            d.method, d.username, d.secret, d.privacy = "snmpv3", user, auth, roles.get("privacy")
            if a := re.search(r"\b(md5|sha)[- ]?(224|256|384|512)?\b", low):
                d.options["auth"] = "md5" if a[1] == "md5" else {"384": "sha512", "512": "sha512", "256": "sha256", "224": "sha256"}.get(a[2] or "", "sha1")
            if p := re.search(r"\b(3des|des|aes)[- ]?(192|256)?\b", low):
                d.options["priv"] = "des" if p[1] == "des" else "aes256" if p[2] == "256" else "aes128"
        else:
            d.method = "snmpv3"
        return
    shell = next((m for m in seen if m in ("api-ssl", "api", "ssh", "telnet")), "")
    snmp = next((m for m in seen if m in ("snmpv1", "snmp")), "")
    if login is not None and not shell:
        shell = {"mikrotik": "api"}.get(v, "ssh" if v.startswith(("cisco", "huawei")) else "")
        d.assumed_method = bool(shell)
    if shell and login is not None and not (shell == "ssh" and v not in ("mikrotik", "cisco_ios", "cisco_xe", "cisco_nxos", "huawei_vrp", "huawei_olt")) and not (shell.startswith("api") and v not in ("mikrotik", "")):
        d.method, d.username, d.secret = shell, user, login
        if shell.startswith("api") and not v:
            d.vendor = "mikrotik"  # only MikroTik has this interface
        if comm is not None:
            d.extra.append(("SNMP community", "", comm))
        return
    if comm is not None:
        d.method, d.secret = snmp or "snmp", comm
        if login is not None:
            d.extra.append((f"{shell or 'login'}", user, login))
        return
    if login is not None:
        d.extra.append((shell or "login", user, login))
    d.method = shell or snmp or ("ping" if "ping" in seen else "")


def site_of(seg: str) -> str:
    if m := re.search(r"\b(?:at|in|from|on)\s+(?:the\s+)?([A-Z][\w-]*(?:\s+[A-Z][\w-]*){0,2})\s+(?:site|branch|pop|tower|office|datacenter|data center)\b", seg):
        return m[1]
    if m := re.search(r"\b(?:site|location|branch|pop)\s*(?:is\b|=|:)?\s+([A-Z][\w-]*(?:\s+[A-Z][\w-]*){0,2})(?=\s*(?:[,.;]|$|with\b|and\b))", seg):
        return m[1]
    return ""


def device(seg: str, known: Iterable[str]) -> Dev | None:
    m = next((m for m in IP.finditer(seg) if not re.search(r"\b(?:gateway|gw|dns|via|next[- ]hop|peer|ntp|vlan|lan|subnet|from)\s*(?:is|=|:)?\s*$", seg[:m.start()], re.I)), None)
    if not m:
        return None
    try:
        ip = ipaddress.ip_address(m[1])
        if m[2] and ipaddress.ip_interface(f"{m[1]}/{m[2]}").network.network_address == ip and int(m[2]) < 31:
            return None  # a network, not a device
    except ValueError:
        return None
    d = Dev(address=str(ip), vendor=_first(VENDORS, seg), device_type=_first(TYPES, seg), site=site_of(seg), text=seg)
    if d.vendor.endswith("_olt"):
        d.device_type = "olt"
    if not d.device_type and (o := OTHER_TYPES.search(seg)):
        d.other_type = o[1].lower()
    d.name = _name(seg, m.start(), m.end(), known)
    if not d.name:
        d.auto_name = True
        d.name = f"{ {'mikrotik': 'MikroTik', 'vsol_olt': 'VSOL OLT', 'huawei_olt': 'Huawei OLT'}.get(d.vendor) or (d.vendor.split('_')[0] or d.device_type or 'device').capitalize()} {ip}"
    d.name = d.name[:1].upper() + d.name[1:]
    if m[3]:
        d.port = int(m[3])
    access(seg, d)
    return d


# ---------------------------------------------------------------- connections, backups, VLANs
_JOIN = re.compile(r"\s+(?:is\s+|are\s+)?(?:directly\s+)?(?:connected|connects|connect|linked|links|goes|uplinks?|plugged|patched)\s+(?:is\s+)?(?:to|with|into)\s+", re.I)
_PORT = re.compile(r"^(?:\s*(?:port|interface|on|via|its|the|from|se|,)\b)*\s*(?:port\s*)?((?:[a-z][\w-]*?[-/]?)?\d[\w/.:-]*|(?:sfp|ether|ge|gi|te|xe|wlan|bridge|bond)[\w/+.: -]*?)(?=[\s,.;)]|$)", re.I)


def _end(text: str, known: Iterable[str]) -> tuple[str, str]:
    """Device and port at one end of a connection."""
    text = text.strip(" .,")
    hits = mentions(text, known)
    if hits:
        a, b, name = hits[0]
        after, before = text[b:], text[:a]
    else:
        m = re.search(r"(?<![\w-])([A-Za-z][\w]*(?:[-_ ]?\d+|[-_][\w-]+))(?![\w-])", text)
        if not m or m[1].lower().startswith(("port", "vlan", "ether", "sfp", "ge", "gi")):
            return "", ""
        name, after, before = m[1], text[m.end():], text[:m.start()]
    if p := _PORT.match(after):
        return name, p[1].strip()
    p = re.search(r"\b(?:port|interface)\s+(\S+)\s+(?:of|on)\s*(?:the\s+)?$", before, re.I)
    return name, p[1] if p else ""


def links(seg: str, known: Iterable[str]) -> list[Link]:
    known = list(known)
    if m := re.search(r"\bbackup\s+(?:device\s+|router\s+|switch\s+|link\s+|path\s+)?(?:of|for)\s+(.+?)\s+(?:is|=|:|hai)\s+(.+)$", seg, re.I) or re.search(r"^(.+?)(?:'s|\s+ka|\s+ki)\s+backup\s+(?:is\s+|=\s*|:\s*)?(.+?)(?:\s+hai)?\.?$", seg, re.I):
        main, other = m[1], m[2]
    elif m := re.search(r"^(.+?)\s+is\s+(?:the\s+|a\s+)?backup\s+(?:of|for)\s+(.+)$", seg, re.I):
        main, other = m[2], m[1]
    else:
        m = None
    if m:
        hit = mentions(main, known)
        if not hit:
            return []
        o = mentions(other, known)
        return [Link(hit[0][2], "", o[0][2] if o else other.strip(" .")[:300], "", "backup", seg)]
    parts = _JOIN.split(seg)
    if len(parts) != 2:
        return []
    (a, ap), (b, bp) = _end(parts[0], known), _end(parts[1], known)
    return [Link(a, ap, b, bp, "link", seg)] if a and b and norm(a) != norm(b) else []


def vlans(seg: str) -> list[tuple[int, str]]:
    out = []
    for m in re.finditer(r"\bvlan\s*(?:id\s*)?(\d{1,4})\s*(?:is\b|=|:|for\b|named\b|called\b|\()\s*(?:for\s+|the\s+|used\s+for\s+|called\s+|named\s+)*([A-Za-z][\w &/.-]{1,60}?)(?=\s*(?:[,;)]|\.(?:\s|$)|$|\band\s+vlan\b))", seg, re.I):
        if 1 <= int(m[1]) <= 4094:
            out.append((int(m[1]), m[2].strip()))
    return out


def lans(seg: str) -> list[tuple[str, str]]:
    out = []
    for m in re.finditer(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})(?![\d.])", seg):
        try:
            n = ipaddress.ip_network(m[1])
        except ValueError:
            continue
        if n.prefixlen < 31 and re.search(r"\b(?:lan|subnet|network|range|pool|block)\b", seg, re.I):
            name = re.search(r"([A-Z][\w-]*(?:\s+[A-Z][\w-]*){0,2})\s+(?:LAN|lan|subnet|network|pool|range)\b", seg[:m.start()])
            out.append((str(n), name[1] if name and name[1].lower() not in LEAD else ""))
    return out


# ---------------------------------------------------------------- what is asked for
QUESTION = re.compile(r"\?\s*$|^\s*(?:(?:please|pls|hey|ok|and|agent|uplinko|can you|could you)[,\s]+)*(?:what|which|who|whom|whose|when|where|why|how|is|are|was|were|does|do|did|has|have|show|list|tell|give\s+me|display|find|search|explain|"
                      r"summari[sz]e|summary|overview|describe|report|status|details?\s+of|kya|kia|kaun|kon|konsa|kaunsa|kitn\w+|kahan|kab|batao|bata|dikhao|dikha)\b|\b(?:batao|bata\s*do|dikhao|dikha\s*do|kya\s+hai|kia\s+hai|kahan\s+hai)\s*[.!]*$", re.I)
_COLLECT = re.compile(r"\b(?:collect|gather|scan|discover|fetch|refresh|re-?read|poll|audit|inspect|organi[sz]e|read|check)\b", re.I)
_OBJECTS = re.compile(r"\b(?:network|networks|devices?|routers?|switch(?:es)?|olts?|onus?|interfaces?|ports?|traffic|vlans?|ip|addresses|topology|connections?|links?|information|info|everything|all|data|statistics|status|sites?|mikrotiks?|core|details)\b", re.I)
_REFUSE = re.compile(r"^\s*(?:(?:please|pls|now|ok|agent|uplinko|can you|could you)[,\s]+)*(?:reboot|restart|reset|shut\s*down|shutdown|power\s+off|disable|enable|configure|block|unblock|fail\s*over|switch\s+(?:over|to|the\s+traffic|traffic)|"
                     r"(?:change|set|remove|delete|add|create|apply|push)\s+(?:the\s+|a\s+)?(?:config\w*|route|firewall|vlan\s+\d+\s+(?:on|to|from)|port\s+\S+\s+to|interface\s+\S+\s+(?:on|to|from))|run\s+(?:the\s+)?command)\b", re.I)
_DELETE = re.compile(r"^\s*(?:(?:please|pls|agent|uplinko)[,\s]+)*(?:delete|remove|forget|erase|clear|wipe)\b", re.I)
_HELLO = re.compile(r"^\W*(?:hi|hello|hey|salam|aoa|assalam\S*(?:\s+o?\s*\S+)?|thanks|thank you|shukria|ok|okay|test|testing|help)(?:\s+(?:there|agent|uplinko))?\W*$", re.I)
WANTS = {"interfaces": r"\binterfaces?\b|\bports?\b", "addresses": r"\bip\b|\baddress(?:es)?\b|\bsubnets?\b", "vlans": r"\bvlans?\b", "traffic": r"\btraffic\b|\bstatistics\b|\bbandwidth\b|\butili[sz]ation\b|\bupload\b|\bdownload\b",
         "links": r"\bconnections?\b|\bconnected\b|\blinks?\b|\btopology\b|\bneighbou?rs?\b", "paths": r"\bbackup\b|\bprimary\b|\bpaths?\b"}


def network_name(text: str, known: Iterable[str]) -> tuple[str, bool]:
    """The network that the text names, and whether it says that the network is new."""
    new = bool(re.search(r"\b(?:new|create|add|make|start)\s+(?:a\s+|the\s+)?(?:new\s+)?(?:[\w&-]+\s+){0,4}network\b", text, re.I))
    hits = [n for _, _, n in mentions(text, [*known, *(f"{k} network" for k in known)])]
    if hits:
        real = {norm(k): k for k in known}
        for h in hits:
            if k := real.get(norm(h)) or real.get(norm(re.sub(r"\s*network$", "", h, flags=re.I))):
                return k, False
    if m := re.search(r"\bnetwork\s+(?:called|named)\s+[\"“']?([\w&-]+(?:\s+[A-Z][\w&-]*){0,3})", text, re.I) or re.search(r"[\"“']([^\"”'\n]{2,60})[\"”']\s+network\b", text):
        return m[1].strip()[:120], new
    for m in re.finditer(r"((?:[A-Z][\w&-]*\s+){1,4})Network\b|((?:[A-Z][\w&-]*\s+){1,4})network\b", text):
        words = (m[1] or m[2]).split()
        while words and words[0].lower() in PLAINWORDS | LEAD:
            words.pop(0)
        if words:
            return " ".join(words)[:110] + " Network", new
    if m := re.search(r"\b(?:my|our|the)\s+(core|distribution|access|backbone|office|home|customer|management|campus)\s+network\b", text, re.I):
        return f"{m[1].capitalize()} Network", new
    return "", new


def wants(text: str) -> tuple[set[str], set[str]]:
    types = {t for t, r in TYPES if re.search(r, text, re.I)}
    return types, {w for w, r in WANTS.items() if re.search(r, text, re.I)}


def read(text: str, devices: Iterable[str] = (), networks: Iterable[str] = ()) -> Read:
    from . import configfile, memory
    text = text.strip()
    r, known = Read(), list(devices)
    r.network, r.new_network = network_name(text, networks)
    r.types, r.wants = wants(text)
    r.names = list(dict.fromkeys(n for _, _, n in mentions(text, known)))
    markers = {int(x) for x in MARKER.findall(text)}
    if configfile.kind_of(text) == "wireguard":
        r.wireguard = text[re.search(r"(?m)^\s*\[Interface\]", text).start():]
        r.rest = [h for h in [text[:len(text) - len(r.wireguard)].strip()] if h]
        return r
    if configfile.kind_of(text):
        r.rest = [text]
        r.unplaced = sorted(markers)
        r.kind = "config"
        return r
    if _HELLO.match(text):
        r.kind = "help"
        return r
    note = memory.wanted(text)
    if note is not None and not IP.search(note):
        r.kind, r.rest = "note", [note]
        r.unplaced = sorted(markers)
        r.shared = bool(re.search(r"\b(?:for|with)\s+(?:everyone|everybody|all|the\s+team|my\s+team|the\s+network)\b|\bshared\b", text[:80], re.I))
        return r
    if not markers and _DELETE.match(text) or _REFUSE.match(text):
        r.kind = "delete" if _DELETE.match(text) and not _REFUSE.match(text) else "refuse"
        return r
    if re.search(r"\b(stop|pause|disable|end|don'?t)\s+(?:the\s+)?(?:monitor\w*|watch\w*|polling)", text, re.I):
        r.kind = "unmonitor"
        return r
    if m := re.match(r"\s*(?:please\s+)?rename\s+(?:the\s+)?(?:device\s+)?(.+?)\s+(?:to|as)\s+[\"“']?(.+?)[\"”'.]*$", text, re.I):
        r.kind, r.rename = "rename", (r.names[0] if r.names else m[1], m[2][:120])
        return r
    if QUESTION.search(text) and not markers and not (re.match(r"\s*(?:please\s+)?(?:can|could)\s+you\b", text, re.I) and _COLLECT.search(text)):
        r.kind = "question"
        return r
    for seg in _segments(text):
        used = False
        if (d := device(seg, [*known, *(x.name for x in r.devices)])) is not None:
            same = next((x for x in r.devices if norm(x.name) == norm(d.name) or x.address == d.address), None)
            if same:
                for k in ("vendor", "device_type", "method", "username", "secret", "privacy", "port", "site"):
                    if getattr(d, k) not in ("", None):
                        setattr(same, k, getattr(d, k))
            else:
                r.devices.append(d)
            used = True
        names = [*known, *(x.name for x in r.devices), *(n for x in r.links for n in ((x.a, x.b) if x.kind == "link" else (x.a,)))]
        if found := links(seg, names):
            r.links += found
            used = True
        if v := vlans(seg):
            r.vlans += v
            used = True
        if n := lans(seg):
            r.lans += n
            used = True
        if not used and (n := mentions(seg, names)) and (v := _first(VENDORS, seg)):
            used = True  # "Core-R1 is a MikroTik"
            d = next((x for x in r.devices if norm(x.name) == norm(n[0][2])), None)
            if not d:
                d = Dev(name=n[0][2], text=seg)
                r.devices.append(d)
            d.vendor, d.device_type = v, _first(TYPES, seg) or ("olt" if v.endswith("_olt") else d.device_type)
            access(seg, d)
        if not used and MARKER.search(seg):
            used = _login_for(seg, r, known)
        if not used and not _only_request(seg):
            r.rest.append(seg)
    r.collect = bool(_COLLECT.search(text) and _OBJECTS.search(text))
    if re.search(r"\b(?:monitor|watch|keep\s+an\s+eye|alert\s+me|notify\s+me|tell\s+me\s+(?:when|if))\b", text, re.I) and not r.devices:
        r.kind = "monitor"
        r.rest = [x for x in r.rest if not re.search(r"\b(?:monitor|watch|alert|notify|tell\s+me)\b", x, re.I)]
    elif r.collect and not r.devices and not r.links:
        r.kind = "collect"
    placed = {n for d in r.devices for n in (d.secret, d.privacy, *(x[2] for x in d.extra)) if n is not None}
    r.unplaced = sorted(markers - placed)
    return r


def _login_for(seg: str, r: Read, known: list[str]) -> bool:
    """A sentence with only a login: for the device it names, for all, or for the device described just before."""
    named = [n for _, _, n in mentions(seg, [*known, *(d.name for d in r.devices)])]
    if named:
        for n in dict.fromkeys(named):
            d = next((x for x in r.devices if norm(x.name) == norm(n)), None)
            if not d:
                d = Dev(name=n, vendor=_first(VENDORS, seg), text=seg)
                r.devices.append(d)
            access(seg, d)
        return True
    if re.search(r"\b(?:all|every|each|both|same|they|these|sab)\b", seg, re.I) and r.devices:
        for d in r.devices:
            if d.secret is None:
                access(seg, d)
        return True
    if r.devices and re.match(r"\s*(?:the\s+|its\s+|it's\s+|use\s+|with\s+|access\s+(?:is\s+)?(?:by\s+)?)*(?:login|user|username|password|pass|snmp|community|api|ssh|telnet|credentials?|winbox|access)\b", seg, re.I):
        d = r.devices[-1]
        if d.secret is None:
            access(seg, d)
        else:
            e = Dev(vendor=d.vendor)
            access(seg, e)
            if e.secret is not None:
                d.extra.append((e.method, e.username, e.secret))
            d.extra += e.extra
        return True
    return False


def _only_request(seg: str) -> bool:
    """Words that ask for something and hold no fact of their own."""
    if IP.search(seg) or re.search(r"\d{2,}", seg):
        return False
    return bool((_COLLECT.search(seg) and _OBJECTS.search(seg)) or re.search(r"^\s*(?:please|now|then|also|and|here\s+(?:is|are)|these\s+are|this\s+is|following)?\W*(?:(?:add|save|store|register|monitor|remember|create|make)\s+)?(?:(?:a|an|the|my|our|these|this|all|new|following|them|it|to|in|is|are)\s+)*"
                                                                                  r"(?:[\w&-]+\s+){0,3}(?:network|devices?|details|information|list|them|it|routers?|switch(?:es)?|olts?)\W*$", seg, re.I))


# ---------------------------------------------------------------- WireGuard
def wireguard(text: str) -> dict:
    out: dict = {"address": "", "listen_port": None, "private": None, "peers": []}
    section, peer = "", None
    for raw in text.splitlines():
        line = re.sub(r"\s[#;].*$", "", raw).strip()
        if head := re.fullmatch(r"\[(\w+)\]", line):
            section = head[1].lower()
            if section == "peer":
                peer = {"public_key": "", "endpoint": "", "allowed_ips": [], "keepalive": None, "psk": None, "name": ""}
                out["peers"].append(peer)
            continue
        key, eq, value = (x.strip() for x in line.partition("="))
        if not eq:
            if peer is not None and not peer["public_key"] and (c := re.match(r"#\s*(?:name\s*[:=]\s*)?(.{2,60})$", raw.strip())):
                peer["name"] = c[1].strip()
            continue
        key, mark = key.lower(), MARKER.search(value)
        if section == "interface":
            if key == "address":
                out["address"] = value.split(",")[0].strip()
            elif key == "listenport" and value.isdigit():
                out["listen_port"] = int(value)
            elif key == "privatekey" and mark:
                out["private"] = int(mark[1])
        elif peer is not None:
            if key == "publickey":
                peer["public_key"] = value
            elif key == "endpoint":
                peer["endpoint"] = value
            elif key == "allowedips":
                peer["allowed_ips"] += [x.strip() for x in value.split(",") if x.strip()]
            elif key == "persistentkeepalive" and value.isdigit():
                peer["keepalive"] = int(value)
            elif key == "presharedkey" and mark:
                peer["psk"] = int(mark[1])
    return out
