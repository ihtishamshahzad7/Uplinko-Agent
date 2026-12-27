"""Command-line access over SSH, and over Telnet for approved legacy devices. Only fixed read commands are ever sent."""
import base64
import hashlib
import re
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from ..base import AuthError, ConnectorError, FingerprintMismatch, Target

OLD_SSH = ("The device only offers outdated SSH algorithms (SHA-1), which are refused. Update its software, or read it with SNMPv3 instead")


def key_fingerprint(key: Any) -> str:
    return "ssh-sha256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def _transport(target: Target):
    """An SSH connection before any login, so that the device's key can be checked first."""
    import paramiko
    t = None
    try:
        sock = socket.create_connection((target.address, target.port or 22), timeout=target.timeout)
        t = paramiko.Transport(sock)
        t.start_client(timeout=target.timeout)
        t.get_remote_server_key()  # fails here if the device never finished the handshake
        return t
    except paramiko.ssh_exception.IncompatiblePeer as e:
        t.close()
        raise ConnectorError(OLD_SSH) from e
    except (OSError, EOFError, paramiko.SSHException) as e:
        if t:
            t.close()
        raise ConnectorError(f"SSH not reachable on {target.address}:{target.port or 22} ({e})") from e


def host_key_fingerprint(target: Target) -> str:
    """Read the SSH host key before any password is sent."""
    t = _transport(target)
    try:
        return key_fingerprint(t.get_remote_server_key())
    finally:
        t.close()


def check_fingerprint(target: Target, seen: str) -> None:
    if target.fingerprint and target.fingerprint != seen:
        raise FingerprintMismatch("SSH host key changed since first contact. Login was not sent.")


class ExecSession:
    """Runs single commands, each in its own channel. For devices such as RouterOS that support 'ssh host command'."""

    def __init__(self, target: Target):
        import paramiko
        self.t, self.timeout = _transport(target), max(20, target.timeout * 2)
        try:
            self.fingerprint = key_fingerprint(self.t.get_remote_server_key())
            check_fingerprint(target, self.fingerprint)
            self.t.auth_password(target.username, target.secret)
        except paramiko.AuthenticationException as e:
            self.t.close()
            raise AuthError("The device refused the SSH login") from e
        except (paramiko.SSHException, EOFError, OSError) as e:
            self.t.close()
            raise ConnectorError(f"SSH session failed ({e})") from e
        except FingerprintMismatch:
            self.t.close()
            raise

    def run(self, command: str) -> str:
        import paramiko
        try:
            ch = self.t.open_session(timeout=self.timeout)
            ch.settimeout(self.timeout)
            ch.exec_command(command)
            out = b""
            while (part := ch.recv(65536)) and len(out) < 8_000_000:
                out += part
            ch.close()
        except (paramiko.SSHException, EOFError, OSError) as e:
            raise ConnectorError(f"SSH session failed ({e or type(e).__name__})") from e
        return out.decode("utf-8", "replace").replace("\r", "")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.t.close()


# Everything that may be typed after the login. The terminal settings end with the session and change nothing on the device.
READ_ONLY = re.compile(r"(show|display) [^\r\n]+|terminal (width|length) \d+|screen-length 0 temporary|undo smart|scroll|exit|quit|logout|")


class _Guard:
    """Sits between Netmiko and the device. Netmiko sends some commands by itself, so the limit has to be here."""
    _logged_in = False

    def session_preparation(self) -> None:
        self._logged_in = True
        super().session_preparation()  # type: ignore[misc]

    def write_channel(self, out_data: str) -> None:
        if self._logged_in and not READ_ONLY.fullmatch(out_data.strip()):
            raise PermissionError(f"Not a read command: {out_data.strip()[:60]!r}")
        super().write_channel(out_data)  # type: ignore[misc]

    def _disable_infoswitch_cli(self, *a: Any, **k: Any) -> None:
        """Netmiko would send 'infoswitch cli OFF' to a SmartAX OLT, which changes a setting. It is left out."""


def connect(device_type: str, **kw: Any):
    from netmiko.ssh_dispatcher import CLASS_MAPPER
    return type("ReadOnly", (_Guard, CLASS_MAPPER[device_type]), {})(device_type=device_type, **kw)


@contextmanager
def shell(target: Target, device_type: str, telnet: bool, fingerprint: Callable[[Target], str] = host_key_fingerprint) -> Iterator[tuple[Any, str]]:
    """An interactive session (Netmiko). Yields the connection and the host key; Telnet has no key to check."""
    from netmiko.exceptions import NetmikoAuthenticationException, NetmikoBaseException
    name, fp = "Telnet" if telnet else "SSH", ""
    if not telnet:
        fp = fingerprint(target)
        check_fingerprint(target, fp)
    try:
        with connect(device_type=device_type + ("_telnet" if telnet else ""), host=target.address, port=target.port or (23 if telnet else 22),
                            username=target.username, password=target.secret, conn_timeout=target.timeout, fast_cli=False) as c:
            yield c, fp
    except NetmikoAuthenticationException as e:
        raise AuthError(f"The device refused the {name} login") from e
    except (NetmikoBaseException, OSError, EOFError, ValueError) as e:
        text = re.sub(re.escape(target.secret), "[removed]", str(e)) if target.secret else str(e)
        raise ConnectorError(f"{name} session failed ({text.splitlines()[0] if text else type(e).__name__})") from e
