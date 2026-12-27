"""SIMULATED services for the protocol tests.

Real software where it exists (Net-SNMP agent, OpenSSL servers, Unbound, chrony), otherwise a small server that speaks
the real protocol (SSH through Paramiko, Telnet, a TLS 1.0 greeting). None of this is a real network device.
"""
import datetime as dt
import ipaddress
import shutil
import socket
import socketserver
import ssl
import struct
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import paramiko
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

NOW = dt.datetime.now(dt.UTC)


def free_port(kind=socket.SOCK_STREAM) -> int:
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port: int, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            socket.create_connection(("127.0.0.1", port), 0.3).close()
            return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"nothing listens on {port}")


# ---------------------------------------------------------------- certificates
class CA:
    def __init__(self, name="Lab Root CA"):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        self.cert = self._sign(self.name, self.key.public_key(), NOW - dt.timedelta(days=400), NOW + dt.timedelta(days=4000), ca=True)
        self.pem = self.cert.public_bytes(serialization.Encoding.PEM).decode()

    def _sign(self, subject, public, start, end, names=(), ca=False, algo=None):
        ski = x509.SubjectKeyIdentifier.from_public_key(self.key.public_key())
        b = (x509.CertificateBuilder().subject_name(subject).issuer_name(self.name).public_key(public).serial_number(x509.random_serial_number())
             .not_valid_before(start).not_valid_after(end).add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ski), critical=False)
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False))
        if ca:
            b = b.add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
        if names:
            alt = [x509.IPAddress(ipaddress.ip_address(n)) if n[0].isdigit() else x509.DNSName(n) for n in names]
            b = b.add_extension(x509.SubjectAlternativeName(alt), critical=False)
        return b.sign(self.key, algo or hashes.SHA256())

    def issue(self, folder: Path, names=("lab.test",), days=90.0, started=30, key=None) -> Path:
        """Certificate, chain and key in one file."""
        key = key or ec.generate_private_key(ec.SECP256R1())
        end = NOW + dt.timedelta(days=days)
        c = self._sign(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])]), key.public_key(), min(NOW, end) - dt.timedelta(days=started), end, names)
        f = folder / f"{names[0].replace('*', 'x')}-{days}-{time.monotonic_ns()}.pem"
        f.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
                      + c.public_bytes(serialization.Encoding.PEM) + self.pem.encode())
        return f


def weak_rsa():
    return rsa.generate_private_key(65537, 1024)


class Web:
    """HTTP or HTTPS server. 'answers' maps a path to (status, body, headers)."""

    def __init__(self, pem: Path | None = None, answers=None, delay=0.0):
        outer = self
        self.answers, self.delay, self.seen = answers or {"/": (200, "Welcome to the lab", {})}, delay, []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.seen.append((self.path, dict(self.headers)))
                time.sleep(outer.delay)
                status, body, headers = outer.answers.get(self.path, (404, "no", {}))
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body.encode())
            do_HEAD = do_GET
        self.ctx = None

        class S(ThreadingHTTPServer):
            def handle_error(self, *a):
                pass

            def finish_request(self, request, client_address):
                if outer.ctx:
                    request.settimeout(5)
                    request = outer.ctx.wrap_socket(request, server_side=True)
                super().finish_request(request, client_address)
        if pem:
            self.use(pem)
        self.srv = S(("127.0.0.1", 0), H)
        self.port = self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def use(self, pem: Path):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(pem)
        self.ctx = ctx

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class OpenSSL:
    """A real 'openssl s_server', for protocol versions and ciphers that Python itself no longer offers."""

    def __init__(self, pem: Path, *args: str):
        self.port = free_port()
        self.p = subprocess.Popen(["openssl", "s_server", "-accept", str(self.port), "-cert", str(pem), "-key", str(pem), "-quiet", *args], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_port(self.port)

    def close(self):
        self.p.kill()
        self.p.wait()


# ---------------------------------------------------------------- SSH and Telnet
class MockSSH:
    """An SSH server that answers 'exec' requests and an interactive shell from a table of commands."""

    def __init__(self, commands: dict[str, str], prompt="<SW1>", user="ro", password="pw", key=None):
        self.commands, self.prompt, self.sent, self.logins, self.open = commands, prompt, [], [], []
        self.key = key or paramiko.ECDSAKey.generate()
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        outer = self

        class S(paramiko.ServerInterface):
            def check_auth_password(self, u, p):
                outer.logins.append(u)
                return paramiko.AUTH_SUCCESSFUL if (u, p) == (user, password) else paramiko.AUTH_FAILED

            def get_allowed_auths(self, u):
                return "password"

            def check_channel_request(self, kind, cid):
                return paramiko.OPEN_SUCCEEDED

            def check_channel_pty_request(self, *a):
                return True

            def check_channel_shell_request(self, ch):
                threading.Thread(target=outer.shell, args=(ch,), daemon=True).start()
                return True

            def check_channel_exec_request(self, ch, command):
                threading.Thread(target=outer.once, args=(ch, command.decode()), daemon=True).start()
                return True

        def accept():
            while True:
                try:
                    c, _ = self.sock.accept()
                except OSError:
                    return
                threading.Thread(target=one, args=(c,), daemon=True).start()

        def one(c):
            t = paramiko.Transport(c)
            self.open.append(t)  # a forgotten transport closes its connection
            t.add_server_key(self.key)
            try:
                t.start_server(server=S())
            except (paramiko.SSHException, EOFError):
                pass
        threading.Thread(target=accept, daemon=True).start()

    def once(self, ch, command):
        self.sent.append(command)
        time.sleep(0.02)
        ch.sendall(self.commands.get(command, f"bad command name {command.split()[-1]} (line 1 column 2)\n").encode())
        ch.send_exit_status(0)
        ch.close()

    def shell(self, ch):
        ch.sendall(f"\r\n{self.prompt}".encode())
        interact(lambda: ch.recv(1024), ch.sendall, self.commands, self.prompt, self.sent)

    def close(self):
        self.sock.close()


def interact(recv, send, commands, prompt, sent):
    buf = ""
    while True:
        try:
            d = recv()
        except OSError:
            return
        if not d:
            return
        buf += d.decode(errors="ignore")
        while "\n" in buf or "\r" in buf:
            line, _, buf = buf.replace("\r\n", "\n").replace("\r", "\n").partition("\n")
            cmd = line.strip()
            if cmd:
                sent.append(cmd)
            out = commands.get(cmd, "" if not cmd or cmd.startswith(("terminal ", "screen-", "undo ", "scroll", "enable", "mmi-mode", "config")) else "% Invalid input detected at '^' marker.")
            try:
                send((line + "\r\n" + out.replace("\n", "\r\n") + ("\r\n" if out else "") + prompt).encode())
            except OSError:
                return


class MockTelnet:
    def __init__(self, commands, prompt="Old-SW1#", user="ro", password="pw"):
        self.sent, self.logins = [], []
        outer = self

        class H(socketserver.BaseRequestHandler):
            def line(self):
                b = b""
                while not b.endswith((b"\n", b"\r")):
                    c = self.request.recv(1)
                    if not c:
                        raise OSError
                    if c == b"\xff":  # telnet option: skip command and option
                        self.request.recv(2)
                        continue
                    b += c
                return b.strip().decode()

            def ask(self, text):
                self.request.sendall(text.encode())
                while not (got := self.line()):
                    pass
                return got

            def handle(self):
                try:
                    self.request.sendall(b"\xff\xfb\x01\xff\xfb\x03\r\nUser Access Verification\r\n\r\n")
                    for _ in range(3):
                        u, p = self.ask("Username: "), self.ask("Password: ")
                        outer.logins.append(u)
                        if (u, p) == (user, password):
                            break
                        self.request.sendall(b"\r\n% Login invalid\r\n\r\n")
                    else:
                        return
                    self.request.sendall(f"\r\n{prompt}".encode())
                    interact(lambda: self.request.recv(1024), self.request.sendall, commands, prompt, outer.sent)
                except OSError:
                    pass
        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class OldTLS:
    """Answers every greeting with a TLS 1.0 ServerHello, like equipment from 2008."""

    def __init__(self):
        class H(socketserver.BaseRequestHandler):
            def handle(self):
                d = self.request.recv(4096)
                offered = struct.unpack("!H", d[9:11])[0] if len(d) > 11 else 0
                if offered >= 0x0301:
                    body = b"\x03\x01" + b"R" * 32 + b"\x00" + b"\x00\x05" + b"\x00"
                    hs = b"\x02" + len(body).to_bytes(3, "big") + body
                    self.request.sendall(b"\x16\x03\x01" + struct.pack("!H", len(hs)) + hs)
        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


# ---------------------------------------------------------------- SNMP: a real Net-SNMP agent that is told which values to give
class Agent:
    USERS = {"u256": ("SHA-256", "AES"), "u512": ("SHA-512", "AES-256"), "u1": ("SHA", "AES"), "umd5": ("MD5", "DES")}

    def __init__(self, folder: Path, name="lab-agent", object_id="1.3.6.1.4.1.8072.3.2.10", descr="", values: dict[str, tuple[str, str]] | None = None):
        if not shutil.which("snmpd"):
            pytest.skip("snmpd not installed")
        self.port = free_port(socket.SOCK_DGRAM)
        conf = [f"rocommunity public 127.0.0.1\nsysName {name}\nsysobjectid .{object_id}"]
        if descr:
            conf.append(f"sysDescr {descr}")
        conf += [f"createUser {u} {a} authpass123 {p} privpass123\nrouser {u} auth" for u, (a, p) in self.USERS.items()]
        conf += [f'override .{oid} {t} "{v}"' if t == "octet_str" else f"override .{oid} {t} {v}" for oid, (t, v) in (values or {}).items()]
        f = folder / f"snmpd-{self.port}.conf"
        f.write_text("\n".join(conf) + "\n")
        state = folder / f"state-{self.port}"
        state.mkdir()
        self.p = subprocess.Popen(["snmpd", "-f", "-Lf", str(folder / f"snmpd-{self.port}.log"), "-C", "-c", str(f), "-p", str(state / "pid"), f"udp:127.0.0.1:{self.port}"],
                                  env={"SNMP_PERSISTENT_DIR": str(state), "PATH": "/usr/sbin:/usr/bin", "MIBS": ""})
        time.sleep(1.2)

    def knows(self, user: str) -> bool:
        """Whether Net-SNMP's own client can use this user, so that a missing algorithm is not blamed on our code."""
        a, p = self.USERS[user]
        r = subprocess.run(["snmpget", "-v3", f"-u{user}", "-lauthPriv", f"-a{a}", "-Aauthpass123", f"-x{p}", "-Xprivpass123", f"127.0.0.1:{self.port}", ".1.3.6.1.2.1.1.5.0"],
                           capture_output=True, text=True, env={"MIBS": "", "PATH": "/usr/bin"}, check=False)
        return "lab-agent" in r.stdout

    def close(self):
        self.p.kill()
        self.p.wait()


# ---------------------------------------------------------------- DNS and NTP: real servers
class Unbound:
    def __init__(self, folder: Path):
        if not shutil.which("unbound"):
            pytest.skip("unbound not installed")
        self.port = free_port(socket.SOCK_DGRAM)
        f = folder / "unbound.conf"
        big = "\n".join(f'local-data: "big.lab.test. 60 IN TXT \\"{"x" * 200}{i}\\""' for i in range(30))
        f.write_text(f'''server:
 interface: 127.0.0.1@{self.port}
 username: ""
 chroot: ""
 directory: "{folder}"
 pidfile: "{folder}/u.pid"
 use-syslog: no
 logfile: "{folder}/u.log"
 module-config: "iterator"
 local-zone: "lab.test." static
 local-data: "www.lab.test. 60 IN A 10.10.0.80"
 {big}
remote-control:
 control-enable: no
''')
        self.p = subprocess.Popen(["unbound", "-d", "-c", str(f)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_port(self.port)

    def close(self):
        self.p.kill()
        self.p.wait()


class NTP:
    """A small SNTP server, so that a wrong clock and an unsynchronized server can be simulated."""

    def __init__(self, shift=0.0, stratum=2, leap=0, echo=True):
        class H(socketserver.BaseRequestHandler):
            def handle(self):
                d, s = self.request
                t = time.time() + shift
                stamp = struct.pack("!II", int(t) + 2208988800, int(t % 1 * 2**32))
                s.sendto(bytes([(leap << 6) | (4 << 3) | 4, stratum, 6, 0xEC]) + b"\0" * 8 + (b"GPS\0" if stratum <= 1 else b"\x0a\x0a\0\1") + stamp + (d[40:48] if echo else b"\1" * 8) + stamp + stamp, self.client_address)
        self.srv = socketserver.ThreadingUDPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
