"""MOCK devices and services. They speak the real wire format but are not real hardware or a real model."""
import hashlib
import json
import re
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.connectors.mikrotik.protocol import encode_length

ROUTER = {
    "/system/identity/print": [{"name": "MikroTik-1"}],
    "/system/resource/print": [{"board-name": "CCR2004", "version": "7.16 (stable)", "uptime": "3w2d", "cpu-load": "7",
                                "total-memory": "1000", "free-memory": "750"}],
    "/interface/print": [{"name": "ether1", "type": "ether", "running": "true", "disabled": "false", "mac-address": "AA:BB:CC:00:00:01",
                          "rx-byte": "1000", "tx-byte": "2000", "rx-error": "0", "tx-error": "0", "link-downs": "1"},
                         {"name": "vlan100-azam", "type": "vlan", "running": "true", "disabled": "false"},
                         {"name": "ether9", "type": "ether", "running": "false", "disabled": "true"},
                         {"name": "<pppoe-user1>", "type": "pppoe-in", "running": "true", "disabled": "false", "dynamic": "true"}],
    "/interface/vlan/print": [{"name": "vlan100-azam", "vlan-id": "100", "interface": "ether1"}],
    "/interface/bridge/vlan/print": [{"vlan-ids": "300,310-312", "tagged": "ether1", "untagged": ""}],
    "/ip/address/print": [{"address": "10.20.0.1/24", "interface": "vlan100-azam"}],
    "/ip/route/print": [{"dst-address": "0.0.0.0/0", "gateway": "10.0.0.1", "active": "true"},
                        {"dst-address": "10.20.0.0/24", "gateway": "10.9.9.9", "active": "true"}],
    "/ip/neighbor/print": [{"interface": "ether1", "identity": "Cisco-SW1.example.net", "interface-name": "GigabitEthernet1/0/1",
                            "address": "10.10.0.3", "platform": "cisco"}],
    "/interface/bridge/print": [{"name": "bridge1", "running": "true", "vlan-filtering": "true", "protocol-mode": "rstp"}],
    "/ip/arp/print": [{"address": "10.20.0.9", "mac-address": "AA:BB:CC:00:00:09", "interface": "vlan100-azam"}],
    "/ping": [{"sent": "3", "received": "3"}],
}


class Growing(list):
    """Interface counters that go up with every reading, like on a port with traffic."""
    def __iter__(self):
        for p in list.__iter__(self):
            p["rx-byte"], p["tx-byte"] = str(int(p["rx-byte"]) + 1_000_000), str(int(p["tx-byte"]) + 4_000_000)
        return list.__iter__(self)


class MockRouter:
    def __init__(self, user="ro", password="pw", legacy=False, data=None, host="127.0.0.1", port=0):
        self.data, self.commands = data or {k: list(v) for k, v in ROUTER.items()}, []
        self.closed = False
        outer = self

        class H(socketserver.StreamRequestHandler):
            def word(self):
                b = self.rfile.read(1)
                if not b:
                    raise EOFError
                n = b[0]
                if n >= 0x80:
                    n = ((n & 0x3F) << 8) | self.rfile.read(1)[0]
                return self.rfile.read(n).decode()

            def sentence(self):
                out = []
                while w := self.word():
                    out.append(w)
                return out

            def say(self, *words):
                self.wfile.write(b"".join(encode_length(len(w.encode())) + w.encode() for w in words) + b"\0")

            def handle(self):
                authed = False
                try:
                    while True:
                        s = self.sentence()
                        attrs = dict(w[1:].split("=", 1) for w in s[1:] if w.startswith("="))
                        if s[0] == "/login":
                            if legacy and "response" not in attrs:
                                self.say("!done", "=ret=" + "ab" * 16)
                                continue
                            want = "00" + hashlib.md5(b"\0" + password.encode() + bytes.fromhex("ab" * 16)).hexdigest()
                            authed = attrs.get("name") == user and (attrs.get("response") == want if legacy else attrs.get("password") == password)
                            if not authed:
                                self.say("!trap", "=message=invalid user name or password (6)")
                            self.say("!done")
                            continue
                        assert authed
                        outer.commands.append(s[0])
                        rows = outer.data.get(s[0])
                        if "=count-only=" in s and rows is not None:
                            self.say("!done", f"=ret={len(rows)}")
                            continue
                        want = next((w[len("?dst-address="):] for w in s if w.startswith("?dst-address=")), None)
                        if want and rows:
                            rows = [r for r in rows if r.get("dst-address") == want]
                        if rows is None:
                            self.say("!trap", "=message=no such command prefix")
                        for r in rows or []:
                            self.say("!re", *(f"={k}={v}" for k, v in r.items()))
                        self.say("!done")
                except (EOFError, ConnectionError, OSError):
                    pass

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self.srv = socketserver.ThreadingTCPServer((host, port), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def port_down(self, name, down=True):
        for i in self.data["/interface/print"]:
            if i["name"] == name:
                i["running"] = "false" if down else "true"

    def close(self):
        if not self.closed:
            self.closed = True
            self.srv.shutdown()
            self.srv.server_close()


class MockOllama:
    """Returns scripted chat messages in order and records what it was asked. The short question "what is this message" has an answer of its own (route), and is recorded apart."""
    route = "work"

    def __init__(self, *messages):
        self.messages, self.requests, self.sorted = list(messages), [], []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if q.get("options", {}).get("num_predict") == 6:
                    outer.sorted.append(q["messages"][-1]["content"])
                    parts = [{"content": outer.route}]
                else:
                    outer.requests.append(q)
                    m = outer.messages.pop(0)
                    words = re.findall(r"\S+\s*|\s+", m.get("content") or "") if "tool_calls" not in m else []   # word by word, as Ollama does it
                    parts = [{"content": w} for w in words] or [m]
                body = "\n".join(json.dumps({"message": x, "done": n == len(parts) - 1}) for n, x in enumerate(parts)).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


SHOW = {
    "show version": """Cisco IOS Software, C2960X Software (C2960X-UNIVERSALK9-M), Version 15.2(4)E8, RELEASE SOFTWARE (fc3)
Technical Support: http://www.cisco.com/techsupport
Copyright (c) 1986-2019 by Cisco Systems, Inc.
Compiled Fri 15-Mar-19 09:57 by prod_rel_team

ROM: Bootstrap program is C2960X boot loader
BOOTLDR: C2960X Boot Loader (C2960X-HBOOT-M) Version 15.2(4r)E3, RELEASE SOFTWARE (fc4)

Cisco-SW1 uptime is 10 weeks, 2 days, 3 hours, 4 minutes
System returned to ROM by power-on
System image file is "flash:/c2960x-universalk9-mz.152-4.E8.bin"

cisco WS-C2960X-24TS-L (APM86XXX) processor (revision D0) with 524288K bytes of memory.
Processor board ID FOC1234X0AB
Last reset from power-on
Configuration register is 0xF
""",
    "show interfaces": """GigabitEthernet1/0/1 is up, line protocol is up (connected)
  Hardware is Gigabit Ethernet, address is 0011.2233.4401 (bia 0011.2233.4401)
  Description: to MikroTik-1
  MTU 1500 bytes, BW 1000000 Kbit/sec, DLY 10 usec,
     reliability 255/255, txload 1/255, rxload 1/255
  Encapsulation ARPA, loopback not set
GigabitEthernet1/0/10 is down, line protocol is down (notconnect)
  Hardware is Gigabit Ethernet, address is 0011.2233.440a (bia 0011.2233.440a)
  Description: Azam Fiber
  MTU 1500 bytes, BW 10000 Kbit/sec, DLY 1000 usec,
     reliability 255/255, txload 1/255, rxload 1/255
  Encapsulation ARPA, loopback not set
GigabitEthernet1/0/24 is administratively down, line protocol is down (disabled)
  Hardware is Gigabit Ethernet, address is 0011.2233.4418 (bia 0011.2233.4418)
  MTU 1500 bytes, BW 10000 Kbit/sec, DLY 1000 usec,
     reliability 255/255, txload 1/255, rxload 1/255
  Encapsulation ARPA, loopback not set
""",
    "show vlan": """
VLAN Name                             Status    Ports
---- -------------------------------- --------- -------------------------------
1    default                          active    Gi1/0/2, Gi1/0/3
100  AZAM-PRIMARY                     active    Gi1/0/10
200  AZAM-BACKUP                      active

VLAN Type  SAID       MTU   Parent RingNo BridgeNo Stp  BrdgMode Trans1 Trans2
---- ----- ---------- ----- ------ ------ -------- ---- -------- ------ ------
1    enet  100001     1500  -      -      -        -    -        0      0
100  enet  100100     1500  -      -      -        -    -        0      0
200  enet  100200     1500  -      -      -        -    -        0      0
""",
    "show interfaces switchport": """Name: Gi1/0/1
Switchport: Enabled
Administrative Mode: trunk
Operational Mode: trunk
Administrative Trunking Encapsulation: dot1q
Operational Trunking Encapsulation: dot1q
Negotiation of Trunking: On
Access Mode VLAN: 1 (default)
Trunking Native Mode VLAN: 1 (default)
Voice VLAN: none
Trunking VLANs Enabled: 100,200
Pruning VLANs Enabled: 2-1001

Name: Gi1/0/10
Switchport: Enabled
Administrative Mode: static access
Operational Mode: static access
Administrative Trunking Encapsulation: dot1q
Negotiation of Trunking: Off
Access Mode VLAN: 100 (AZAM-PRIMARY)
Trunking Native Mode VLAN: 1 (default)
Voice VLAN: none
Trunking VLANs Enabled: ALL
Pruning VLANs Enabled: 2-1001
""",
    "show cdp neighbors detail": """-------------------------
Device ID: MikroTik-1
Entry address(es):
  IP address: 10.10.0.2
Platform: MikroTik,  Capabilities: Router
Interface: GigabitEthernet1/0/1,  Port ID (outgoing port): ether1
Holdtime : 120 sec

Version :
RouterOS 7.16

advertisement version: 1
Management address(es):
  IP address: 10.10.0.2
""",
    "show ip route static": """Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP

Gateway of last resort is 10.10.0.1 to network 0.0.0.0

S*    0.0.0.0/0 [1/0] via 10.10.0.1
""",
    "show ip route connected": """Codes: L - local, C - connected, S - static, R - RIP, M - mobile, B - BGP

Gateway of last resort is 10.10.0.1 to network 0.0.0.0

      10.0.0.0/8 is variably subnetted, 2 subnets, 2 masks
C        10.10.0.0/24 is directly connected, Vlan1
""",
}
