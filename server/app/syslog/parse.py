"""Syslog messages in RFC 5424, RFC 3164 and the forms that MikroTik and Cisco really send."""
import re
from dataclasses import dataclass

from ..core.redact import redact

FACILITY = ("kern", "user", "mail", "daemon", "auth", "syslog", "lpr", "news", "uucp", "cron", "authpriv", "ftp", "ntp", "audit", "alert", "clock",
            "local0", "local1", "local2", "local3", "local4", "local5", "local6", "local7")
SEVERITY = ("Emergency", "Alert", "Critical", "Error", "Warning", "Notice", "Information", "Debug")
WORDS = {"critical": 2, "error": 3, "warning": 4, "info": 6, "debug": 7}  # RouterOS topics
_PRI = re.compile(r"^<(\d{1,3})>")
_5424 = re.compile(r"^1 (\S+) (\S+) (\S+) (\S+) (\S+) (-|(?:\[(?:[^\]\\]|\\.)*\])+) ?(.*)$", re.S)
_3164 = re.compile(r"^((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ \d]\d (?:\d{4} )?\d\d:\d\d:\d\d(?:\.\d+)?)(?: [A-Z]{2,5})?:? (.*)$", re.S)
_TAG = re.compile(r"^([A-Za-z0-9_./-]{1,48})(?:\[\d+\])?: ?(.*)$", re.S)
_CISCO = re.compile(r"%([A-Z0-9_-]+)-([0-7])-([A-Z0-9_]+): ?(.*)$", re.S)
_ROS = re.compile(r"^([a-z0-9-]+(?:,[a-z0-9-]+)+) (.*)$", re.S)
MAX = 4096


@dataclass
class Message:
    facility: str = "user"
    severity: int = 5
    reported_at: str = ""
    program: str = ""
    text: str = ""


def parse(raw: bytes) -> Message:
    s = raw[:MAX * 2].decode("utf-8", "replace").replace("\0", "").strip("\r\n\ufeff ")
    m = Message()
    if (p := _PRI.match(s)) and int(p[1]) <= 191:
        m.facility, m.severity = FACILITY[int(p[1]) // 8], int(p[1]) % 8
        s = s[p.end():]
    if x := _5424.match(s):
        m.reported_at, m.program, s = x[1].strip("-"), x[3].strip("-"), x[7].lstrip("\ufeff") or x[6].strip("-")
    else:
        if x := _3164.match(s):
            m.reported_at, s = x[1], x[2]
            host, _, rest = s.partition(" ")
            if rest and not host.endswith(":") and not _ROS.match(s) and "%" not in host:
                s = rest
        if c := _CISCO.search(s):
            m.program, m.severity, s = f"{c[1]}-{c[3]}", int(c[2]), c[4]
        elif r := _ROS.match(s):
            topics = r[1].split(",")
            m.program, s = topics[0], r[2]
            m.severity = next((WORDS[t] for t in topics if t in WORDS), m.severity)
        elif t := _TAG.match(s):
            m.program, s = t[1], t[2]
    m.program, m.reported_at, m.text = m.program[:80], m.reported_at[:40], redact(s)[:MAX]
    return m
