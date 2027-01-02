import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from ..connectors import SSH_VENDORS, TELNET_VENDORS
from ..core.net import norm_interface, norm_ip, norm_network
from ..core.redact import has_private_key
from ..wireguard.status import valid_key

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


def _opt(fn):
    return AfterValidator(lambda v: fn(v) if v else v)


def _key(v: str) -> str:
    if not valid_key(v):
        raise ValueError("not a WireGuard public key (44 characters, base64)")
    return v


def _endpoint(v: str) -> str:
    m = re.fullmatch(r"(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+):(\d{1,5})", v)
    if not m or not 1 <= int(m[2]) <= 65535:
        raise ValueError("endpoint must look like host:port")
    return v


Ip = Annotated[str, _opt(norm_ip)]
Cidr = Annotated[str, _opt(norm_network)]
IfaceAddr = Annotated[str, _opt(norm_interface)]
Endpoint = Annotated[str, _opt(_endpoint)]
WgKey = Annotated[str, _opt(_key)]
Port = Annotated[int, Field(ge=1, le=65535)]


def _no_key(v: str) -> str:
    if has_private_key(v):
        raise ValueError("contains a private key. Store it under Secrets instead")
    return v


def _custom(v: dict[str, str]) -> dict[str, str]:
    out = {}
    for k, x in v.items():
        k, x = k.strip(), _no_key(x.strip())
        if k:
            if len(k) > 80 or len(x) > 2000:
                raise ValueError("a custom field can have a name of 80 and a value of 2000 characters")
            out[k] = x
    if len(out) > 50:
        raise ValueError("at most 50 custom fields")
    return out


Text = Annotated[str, Field(max_length=20000), AfterValidator(_no_key)]
Custom = Annotated[dict[str, str], AfterValidator(_custom)]

class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginIn(In):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    code: str = Field("", max_length=20)      # of the authenticator app, or a recovery code


class CodeIn(In):
    password: str = Field(max_length=256)
    code: str = Field(max_length=20)


class PasswordIn(In):
    current: str = Field(max_length=256)
    new: str = Field(min_length=12, max_length=256)


class UserIn(In):
    username: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9._-]{3,64}$")]
    full_name: str = Field("", max_length=120)
    role: Literal["admin", "engineer", "operator", "viewer"]
    group_ids: list[int] = []
    is_active: bool = True
    password: str | None = Field(None, min_length=12, max_length=256)


class GroupIn(In):
    custom: Custom = {}
    name: Name
    description: str = Field("", max_length=2000)
    authorized_networks: list[Cidr] = Field(default=[], max_length=100)
    telnet_networks: list[Cidr] | None = Field(default=None, max_length=20)  # administrators only; None = unchanged

    @model_validator(mode="after")
    def _not_everything(self):
        import ipaddress
        for n in map(ipaddress.ip_network, self.authorized_networks):
            if n.prefixlen < (8 if n.version == 4 else 32):
                raise ValueError(f"{n} is too large; authorize only the management networks of this group")
        for n in map(ipaddress.ip_network, self.telnet_networks or []):
            if not n.is_private or n.prefixlen < (20 if n.version == 4 else 64):
                raise ValueError(f"{n}: Telnet is limited to private networks of at most /20")
        return self


class LocationIn(In):
    custom: Custom = {}
    name: Name
    address: str = Field("", max_length=2000)


class OrganizationIn(In):
    custom: Custom = {}
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    contact: str = Field("", max_length=255)
    notes: str = Field("", max_length=4000)


class ClientIn(In):
    custom: Custom = {}
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    client_code: str = Field("", max_length=64)
    location_id: int | None = None
    organization_id: int | None = None
    notes: str = Field("", max_length=4000)


class LanIn(In):
    custom: Custom = {}
    cidr: Annotated[Cidr, Field(min_length=3)]
    name: str = Field("", max_length=120)
    location_id: int | None = None


class SiteIn(In):
    custom: Custom = {}
    name: Name
    location_id: int | None = None
    interface_name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.=+-]{1,15}$")] = "uplinko0"
    endpoint: Endpoint = ""
    listen_port: Port | None = None
    server_public_key: WgKey = ""
    tunnel_address: IfaceAddr = ""


class PeerIn(In):
    custom: Custom = {}
    site_id: int
    name: Name
    public_key: Annotated[WgKey, Field(min_length=44)]
    endpoint: Endpoint = ""
    allowed_ips: list[Cidr] = Field(min_length=1, max_length=100)
    tunnel_address: IfaceAddr = ""
    persistent_keepalive: int | None = Field(None, ge=0, le=65535)


def _snmp(v: dict[str, str]) -> dict[str, str]:
    from ..connectors.snmp.connector import AUTH, PRIV
    from ..connectors.snmp.profiles import profiles
    allowed = {"auth": AUTH, "priv": PRIV, "profile": profiles()}
    for k, x in v.items():
        if k == "context":
            if len(x) > 32:
                raise ValueError("the SNMP context is too long")
        elif k not in allowed or (x and x not in allowed[k]):
            raise ValueError(f"unknown SNMP option {k}={x}")
    return v


SnmpOptions = Annotated[dict[str, str], AfterValidator(_snmp)]


class TelnetIn(In):
    approved: bool
    reason: str = Field("", max_length=300)


def _host(v: str) -> str:
    v = v.strip().lower()
    try:
        return norm_ip(v)
    except ValueError:
        if len(v) > 253 or not re.fullmatch(r"(?!-)[a-z0-9_-]{1,63}(?<!-)(\.(?!-)[a-z0-9_-]{1,63}(?<!-))*\.?", v) or re.fullmatch(r"[\d.]+", v):
            raise ValueError("enter a host name or an IP address, without https:// or a path") from None
        return v


Host = Annotated[str, AfterValidator(_host)]


class CheckOptions(In):
    """Only the options that belong to the kind of check are kept."""
    path: str = Field("", max_length=1000, pattern=r"^(/[\x21-\x7e]*)?$")
    method: Literal["GET", "HEAD"] = "GET"
    expect_status: str = Field("", max_length=60, pattern=r"^(\s*[1-5]\d\d(-[1-5]\d\d)?\s*(,|$))*$")
    contains: str = Field("", max_length=300)
    server_name: str = Field("", max_length=253, pattern=r"^[A-Za-z0-9._-]*$")
    ca: str = Field("", max_length=20000)
    query: str = Field("", max_length=253, pattern=r"^[A-Za-z0-9._-]*$")
    record: Literal["A", "AAAA", "CNAME", "MX", "NS", "TXT", "SOA", "PTR"] = "A"
    expect: str = Field("", max_length=300)
    count: int = Field(5, ge=1, le=20)
    warn_loss_pct: int = Field(20, ge=0, le=100)
    max_offset_ms: int = Field(1000, ge=1, le=86_400_000)
    warn_ms: int | None = Field(None, ge=1, le=120_000)

    @model_validator(mode="after")
    def _ca(self):
        if self.ca:
            if "PRIVATE KEY" in self.ca:
                raise ValueError("this is a private key. Only the certificate of the authority belongs here")
            import ssl
            try:
                ssl.create_default_context(cadata=self.ca)
            except (ssl.SSLError, ValueError):
                raise ValueError("the authority certificate is not valid PEM text") from None
        return self


TLS_OPTIONS = {"server_name", "ca", "warn_ms"}
HTTP_OPTIONS = {"path", "method", "expect_status", "contains", "warn_ms"}
OPTIONS = {"icmp": {"count", "warn_loss_pct", "warn_ms"}, "tcp": {"warn_ms"}, "http": HTTP_OPTIONS, "https": HTTP_OPTIONS | TLS_OPTIONS, "tls": TLS_OPTIONS,
           "dns": {"query", "record", "expect", "warn_ms"}, "ntp": {"max_offset_ms", "warn_ms"}}


class CheckIn(In):
    name: Name
    kind: Literal["icmp", "tcp", "http", "https", "tls", "dns", "ntp"]
    host: Host
    port: Port | None = None
    options: CheckOptions = CheckOptions()
    device_id: int | None = None
    client_id: int | None = None
    enabled: bool = True
    interval_seconds: int = Field(300, ge=30, le=86400)
    timeout_seconds: int = Field(10, ge=1, le=60)
    down_after_failures: int = Field(3, ge=1, le=20)
    custom: Custom = {}

    @model_validator(mode="after")
    def _combo(self):
        if self.kind == "tcp" and not self.port:
            raise ValueError("A TCP check needs a port")
        if self.kind == "dns" and not self.options.query:
            raise ValueError("Enter the name that the DNS server should resolve")
        return self

    def model_dump(self, **kw):
        d = super().model_dump(**kw)
        d["options"] = {k: v for k, v in d["options"].items() if k in OPTIONS[self.kind] and v not in ("", None)}
        return d


class DeviceIn(In):
    custom: Custom = {}
    name: Name
    vendor: Literal["mikrotik", "cisco_ios", "cisco_xe", "cisco_nxos", "huawei_vrp", "huawei_olt", "vsol_olt", "other"] = "other"
    device_type: Literal["router", "switch", "olt", "other"] = "other"
    location_id: int | None = None
    site_id: int | None = None
    mgmt_address: Ip | None = None
    access_method: Literal["none", "ping", "api", "api-ssl", "ssh", "telnet", "snmpv1", "snmp", "snmpv3"] = "none"
    port: Port | None = None
    polling_enabled: bool = False
    poll_interval_seconds: int | None = Field(None, ge=15, le=86400)  # None = as set for the group
    timeout_seconds: int | None = Field(None, ge=2, le=120)
    retries: int | None = Field(None, ge=0, le=5)
    snmp_options: SnmpOptions = {}

    @model_validator(mode="after")
    def _combo(self):
        if self.access_method in ("api", "api-ssl") and self.vendor != "mikrotik":
            raise ValueError("The RouterOS API is only for MikroTik devices")
        if self.access_method == "ssh" and self.vendor not in SSH_VENDORS:
            raise ValueError("SSH collection is available for MikroTik, Cisco and Huawei. Use SNMP for this device")
        if self.access_method == "telnet" and self.vendor not in TELNET_VENDORS:
            raise ValueError("Telnet is available for old Cisco and Huawei devices only")
        self.snmp_options = {k: v for k, v in self.snmp_options.items() if v} if self.access_method.startswith("snmp") else {}
        if self.access_method != "none" and not self.mgmt_address:
            raise ValueError("A management address is needed for this access method")
        return self


class CredentialIn(In):
    username: str = Field("", max_length=120)
    secret: str = Field(min_length=1, max_length=512)
    privacy_secret: str = Field("", max_length=512)  # SNMPv3 encryption password


class MonitoringIn(In):
    enabled: bool = True
    poll_interval_seconds: int = Field(60, ge=15, le=3600)
    full_collect_every: int = Field(15, ge=1, le=1000)
    timeout_seconds: int = Field(15, ge=2, le=120)
    retries: int = Field(1, ge=0, le=5)
    down_after_failures: int = Field(3, ge=1, le=20)
    lan_test_enabled: bool = True
    wg_handshake_max_age: int = Field(180, ge=130, le=86400)
    history_interval_seconds: int = Field(300, ge=60, le=3600)
    renew_reminder_days: int = Field(30, ge=1, le=180)


class SystemIn(In):
    session_hours: int = Field(12, ge=1, le=168)
    event_retention_days: int = Field(180, ge=7, le=3650)
    audio_retention_days: int = Field(0, ge=0, le=365)
    measurement_retention_days: int = Field(90, ge=1, le=1825)
    syslog_retention_days: int = Field(14, ge=1, le=365)
    conversation_retention_days: int = Field(90, ge=0, le=3650)  # 0 = never save
    require_two_factor: Literal["off", "admins", "all"] | None = None   # left out by older programs: stays as it is


class AckIn(In):
    note: str = Field("", max_length=2000)


class UpdateIn(In):
    version: str = Field(pattern=r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")
    password: str = Field(max_length=256)


class AiModelIn(In):
    provider: Literal["ollama", "openai"] = "ollama"          # openai: everything that speaks this format
    url: str = Field("", max_length=300, pattern=r"^(https?://[^\s@]+)?$")   # empty: the AI service of this server
    model: str = Field(min_length=1, max_length=120)
    key: str = Field("", max_length=500)                      # empty: keep the stored one
    think: bool = False
    external: bool = False


class AiIn(In):
    models: list[AiModelIn] = Field(max_length=6)
    embedding: str = Field("", max_length=120)
    fast: str | None = Field(None, max_length=120)   # for conversation, on this server; "off" = the first model does it; left out (by older programs): unchanged


class RestoreIn(In):
    file: str = Field(pattern=r"^uplinko-\d{8}-\d{6}\.tar\.gpg$")
    password: str = Field(max_length=256)


class TextIn(In):
    text: str = Field(min_length=3, max_length=6000)


class ChatTurn(In):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class AskIn(In):
    conversation_id: int | None = None
    question: str = Field(min_length=2, max_length=3000)
    history: list[ChatTurn] = Field(default=[], max_length=20)


# ---------------------------------------------------------------- client accounts and workspace
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Username = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9._-]{3,64}$")]
Permission = Literal["records.write", "alerts.ack", "assistant.use", "monitoring.manage", "groups.manage", "secrets.use"]


class ProfileIn(In):
    contact_name: str = Field("", max_length=160)
    email: str = Field("", max_length=255, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str = Field("", max_length=64)
    address: str = Field("", max_length=2000)
    about: Text = ""
    custom: Custom = {}
    save_conversations: bool = True


class TenantIn(In):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    contact_name: str = Field("", max_length=160)
    email: str = Field("", max_length=255, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str = Field("", max_length=64)
    permissions: list[Permission] = ["records.write", "alerts.ack", "assistant.use", "monitoring.manage", "groups.manage", "secrets.use"]
    max_devices: int = Field(200, ge=0, le=100000)
    max_storage_mb: int = Field(200, ge=0, le=100000)
    internal_notes: str = Field("", max_length=4000)


class NewTenantIn(TenantIn):
    username: Username
    password: str | None = Field(None, min_length=12, max_length=256)  # empty = generated


class StatusIn(In):
    status: Literal["active", "suspended", "disabled"]
    reason: str = Field("", max_length=300)


class LoginNameIn(In):
    username: Username
    full_name: str = Field("", max_length=120)
    password: str | None = Field(None, min_length=12, max_length=256)


class ConfirmIn(In):
    name: str = Field(max_length=160)


class NetworksIn(In):
    networks: list[Cidr] = Field(max_length=100)
    telnet_networks: list[Cidr] | None = Field(default=None, max_length=20)


class ServiceIn(In):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    kind: str = Field("", max_length=60)
    address: str = Field("", max_length=255)
    port: str = Field("", max_length=60)
    lan_id: int | None = None
    device_id: int | None = None
    notes: Text = ""
    custom: Custom = {}


class VlanIn(In):
    vid: int = Field(ge=1, le=4094)
    name: str = Field("", max_length=120)
    custom: Custom = {}


class InterfaceIn(In):
    name: Name
    description: str = Field("", max_length=255)
    addresses: list[IfaceAddr] = Field(default=[], max_length=20)
    vlans: list[Annotated[int, Field(ge=1, le=4094)]] = Field(default=[], max_length=200)


class NoteIn(In):
    title: Title
    body: Text = ""
    tags: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]] = Field(default=[], max_length=20)
    client_id: int | None = None
    device_id: int | None = None
    custom: Custom = {}
    private: bool | None = None  # empty = unchanged, so that an older client cannot publish a private note by editing it

    def model_dump(self, **kw):
        d = super().model_dump(**kw)
        if d.get("private") is None:
            d.pop("private", None)
        return d


class SecretIn(In):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    kind: Literal["wireguard_private_key", "wireguard_preshared_key", "password", "snmp_community", "certificate_key", "other"] = "password"
    username: str = Field("", max_length=160)
    secret: str | None = Field(None, min_length=1, max_length=20000)  # empty on edit = keep


class PasswordCheckIn(In):
    password: str = Field(max_length=256)


class IncidentIn(In):
    title: Title
    description: Text = ""
    status: Literal["open", "investigating", "resolved"] = "open"
    severity: Literal["critical", "major", "minor"] = "minor"
    occurred_at: datetime | None = None
    client_id: int | None = None
    device_id: int | None = None
    alert_id: int | None = None
    custom: Custom = {}


class ReminderIn(In):
    title: Title
    description: Text = ""
    kind: Literal["transmission_review", "maintenance", "expiry", "incident_follow_up", "pending_information", "task"] = "task"
    due_at: AwareDatetime
    repeat: Literal["none", "daily", "weekly", "monthly", "yearly"] = "none"
    client_id: int | None = None
    device_id: int | None = None
    incident_id: int | None = None
    custom: Custom = {}
