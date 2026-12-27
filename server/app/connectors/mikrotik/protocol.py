"""Minimal RouterOS API client with a hard read-only allow-list.

Written in-house: the protocol is small and publicly documented, the common Python client is GPL,
and owning the code lets the write path simply not exist.
Protocol: https://manual.mikrotik.com/docs/developer-guides/api/
"""
import hashlib
import socket
import ssl

from ..base import AuthError, ConnectorError, FingerprintMismatch, Target

# Nothing outside this set can be sent to a router (apart from the login itself).
ALLOWED = frozenset({
    "/system/identity/print", "/system/resource/print", "/interface/print", "/interface/vlan/print",
    "/interface/bridge/vlan/print", "/ip/address/print", "/ip/route/print", "/ip/neighbor/print", "/interface/bridge/print", "/ip/arp/print", "/ping",
})
MAX_ROWS = 20000


def encode_length(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return (n | 0x8000).to_bytes(2, "big")
    if n < 0x200000:
        return (n | 0xC00000).to_bytes(3, "big")
    if n < 0x10000000:
        return (n | 0xE0000000).to_bytes(4, "big")
    return b"\xf0" + n.to_bytes(4, "big")


class RouterOSClient:
    def __init__(self, target: Target, tls: bool):
        self.fingerprint = ""
        port = target.port or (8729 if tls else 8728)
        try:
            self.sock: socket.socket = socket.create_connection((target.address, port), timeout=target.timeout)
            self.sock.settimeout(target.timeout)
            if tls:
                self._wrap_tls(target)
        except (OSError, ssl.SSLError) as e:
            raise ConnectorError(f"RouterOS API not reachable on {target.address}:{port} ({e})") from e
        self.buf = self.sock.makefile("rb")
        try:
            self._login(target.username, target.secret)
        except BaseException:
            self.close()
            raise

    def _wrap_tls(self, target: Target) -> None:
        # Routers normally carry self-signed certificates, so the certificate is pinned on first contact
        # (like SSH host keys) instead of being checked against public CAs.
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        s = ctx.wrap_socket(self.sock)
        self.sock = s
        cert = s.getpeercert(binary_form=True) or b""
        self.fingerprint = "tls-sha256:" + hashlib.sha256(cert).hexdigest()
        if target.fingerprint and target.fingerprint != self.fingerprint:
            s.close()
            raise FingerprintMismatch("Router certificate changed since first contact. Login was not sent.")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    # -- wire format
    def _send(self, words: list[str]) -> None:
        data = b"".join(encode_length(len(b)) + b for b in (w.encode() for w in words)) + b"\x00"
        self.sock.sendall(data)

    def _read(self, n: int) -> bytes:
        d = self.buf.read(n)
        if d is None or len(d) != n:
            raise ConnectorError("RouterOS closed the connection")
        return d

    def _read_word(self) -> str:
        c = self._read(1)[0]
        if c < 0x80:
            n = c
        elif c < 0xC0:
            n = ((c & 0x3F) << 8) | self._read(1)[0]
        elif c < 0xE0:
            n = ((c & 0x1F) << 16) | int.from_bytes(self._read(2), "big")
        elif c < 0xF0:
            n = ((c & 0x0F) << 24) | int.from_bytes(self._read(3), "big")
        else:
            n = int.from_bytes(self._read(4), "big")
        if n > 1_000_000:
            raise ConnectorError("Invalid data from RouterOS API")
        return self._read(n).decode("utf-8", "replace") if n else ""

    def _read_sentence(self) -> list[str]:
        words = []
        while w := self._read_word():
            words.append(w)
        return words

    def _exchange(self, words: list[str]) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        trap = ""
        try:
            self._send(words)
            while True:
                s = self._read_sentence()
                if not s:
                    continue
                attrs = {}
                for w in s[1:]:
                    if w.startswith("="):
                        k, _, v = w[1:].partition("=")
                        attrs[k] = v
                if s[0] == "!re":
                    if len(rows) < MAX_ROWS:
                        rows.append(attrs)
                elif s[0] == "!trap":
                    trap = attrs.get("message", "command refused")
                elif s[0] == "!fatal":
                    raise ConnectorError("RouterOS: " + " ".join(s[1:]))
                elif s[0] == "!done":
                    if trap:
                        raise ConnectorError(f"RouterOS: {trap}")
                    return rows or ([attrs] if attrs else [])
        except OSError as e:
            raise ConnectorError(f"RouterOS connection failed ({e})") from e

    def _login(self, user: str, password: str) -> None:
        try:
            r = self._exchange(["/login", f"=name={user}", f"=password={password}"])
            if r and "ret" in r[0]:  # RouterOS before 6.43
                digest = hashlib.md5(b"\x00" + password.encode() + bytes.fromhex(r[0]["ret"]), usedforsecurity=False)
                self._exchange(["/login", f"=name={user}", f"=response=00{digest.hexdigest()}"])
        except ConnectorError as e:
            if str(e).startswith("RouterOS: "):
                raise AuthError("Router refused the login (check user, password, and that its group has api + read)") from e
            raise

    def query(self, command: str, *words: str) -> list[dict[str, str]]:
        if command not in ALLOWED:
            raise PermissionError(f"Command not in the read-only allow-list: {command}")
        return self._exchange([command, *words])

    def count(self, command: str, *words: str) -> int:
        """Number of rows without transferring them."""
        r = self.query(command, "=count-only=", *words)
        return int(r[0].get("ret", 0)) if r and r[0].get("ret", "").isdigit() else 0
