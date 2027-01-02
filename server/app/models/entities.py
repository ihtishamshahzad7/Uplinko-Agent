from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

VERIFICATION = ("LEARNED", "UNVERIFIED", "VERIFIED")
STATUSES = ("HEALTHY", "DEGRADED", "DOWN", "UNKNOWN", "STALE", "UNVERIFIED")


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(column_0_label)s", "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s", "fk": "fk_%(table_name)s_%(column_0_name)s",
        "pk": "pk_%(table_name)s"})
    type_annotation_map = {datetime: DateTime(timezone=True), dict[str, Any]: JSON, list[Any]: JSON}


class Stamped:
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)


class Owned(Stamped):
    """Group-owned record. The migration puts every table with a group_id under row-level security."""
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    # The client account that owns the record. A database trigger copies it from the group, so it cannot be set wrongly.
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    custom: Mapped[dict[str, Any]] = mapped_column(default=dict)  # the user's own fields: name -> text
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual, excel, voice, device, neighbor, librenms
    source_ref: Mapped[str] = mapped_column(String(300), default="")  # file, sheet and row, or voice session
    verification_state: Mapped[str] = mapped_column(String(12), default="LEARNED")
    last_verified_at: Mapped[datetime | None]


# ---------------------------------------------------------------- identity
class Permission(Base):
    __tablename__ = "permissions"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    description: Mapped[str] = mapped_column(String(200), default="")


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    permission: Mapped[str] = mapped_column(ForeignKey("permissions.name", ondelete="CASCADE"), primary_key=True)


class Role(Stamped, Base):
    __tablename__ = "roles"
    name: Mapped[str] = mapped_column(String(20), unique=True)  # admin, engineer, operator, viewer
    description: Mapped[str] = mapped_column(String(200), default="")
    grants: Mapped[list[RolePermission]] = relationship(lazy="selectin", viewonly=True)


class Tenant(Stamped, Base):
    """A client account. Everything a client enters belongs to one of the client's groups, and so to its tenant."""
    __tablename__ = "tenants"
    name: Mapped[str] = mapped_column(String(160), unique=True)
    status: Mapped[str] = mapped_column(String(12), default="active")  # active, suspended (no sign-in), disabled (no sign-in, no monitoring)
    status_reason: Mapped[str] = mapped_column(String(300), default="")
    contact_name: Mapped[str] = mapped_column(String(160), default="")
    email: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(64), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    about: Mapped[str] = mapped_column(Text, default="")
    custom: Mapped[dict[str, Any]] = mapped_column(default=dict)
    permissions: Mapped[list[Any]] = mapped_column(default=list)      # what the administrator allows this client to do
    save_conversations: Mapped[bool] = mapped_column(Boolean, default=True)
    max_devices: Mapped[int] = mapped_column(default=200)
    max_storage_mb: Mapped[int] = mapped_column(default=200)
    internal_notes: Mapped[str] = mapped_column(Text, default="")     # never shown to the client


class User(Stamped, Base):
    __tablename__ = "users"
    username: Mapped[str] = mapped_column(String(64), unique=True)
    full_name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"))
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login_at: Mapped[datetime | None]
    totp_enc: Mapped[str] = mapped_column(String(400), default="")       # key of the authenticator app, encrypted; valid only with totp_on
    totp_on: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_step: Mapped[int] = mapped_column(BigInteger, default=0)          # time step of the last accepted code; a code works once
    recovery: Mapped[list[Any]] = mapped_column(default=list)              # hashes of the recovery codes that are left
    role: Mapped[Role] = relationship(lazy="joined")
    tenant: Mapped[Tenant | None] = relationship(lazy="select")  # loaded only after the session scope is set
    memberships: Mapped[list["GroupMembership"]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    visible_groups = frozenset()  # filled for each request by auth.deps
    seen = None                   # position in the change history that the client had read, if it says so


class UserSession(Stamped, Base):
    __tablename__ = "user_sessions"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    client_ip: Mapped[str] = mapped_column(String(64), default="")
    client: Mapped[str] = mapped_column(String(60), default="")            # which program, as it names itself
    last_seen_at: Mapped[datetime | None]


class RequestKey(Base):
    """Answers to requests that carried an Idempotency-Key, kept for a day. Only the server itself reads this table."""
    __tablename__ = "request_keys"
    __table_args__ = (UniqueConstraint("user_id", "key"), Index("ix_request_keys_created_at", "created_at"))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(80))
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[int | None]                       # empty = still being processed
    response: Mapped[Any | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=now)


class Group(Stamped, Base):
    __tablename__ = "groups"
    __table_args__ = (UniqueConstraint("tenant_id", "name", postgresql_nulls_not_distinct=True),)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    custom: Mapped[dict[str, Any]] = mapped_column(default=dict)
    requested_networks: Mapped[list[Any]] = mapped_column(default=list)  # asked for by a client, waiting for an administrator
    description: Mapped[str] = mapped_column(Text, default="")
    # Networks an admin allows the server to contact for this group. Empty = contact nothing.
    authorized_networks: Mapped[list[Any]] = mapped_column(default=list)
    # Isolated management networks in which an administrator tolerates Telnet. Each device also needs its own approval.
    telnet_networks: Mapped[list[Any]] = mapped_column(default=list)


class GroupMembership(Stamped, Base):
    __tablename__ = "group_memberships"
    __table_args__ = (UniqueConstraint("user_id", "group_id"),)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))


# ---------------------------------------------------------------- inventory
class Location(Owned, Base):
    __tablename__ = "locations"
    __table_args__ = (UniqueConstraint("group_id", "name"),)
    name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(Text, default="")


class Organization(Owned, Base):
    """A company that owns one or more clients (connections) in a group."""
    __tablename__ = "organizations"
    __table_args__ = (UniqueConstraint("group_id", "name"),)
    name: Mapped[str] = mapped_column(String(160))
    contact: Mapped[str] = mapped_column(String(255), default="")
    notes: Mapped[str] = mapped_column(Text, default="")


class Client(Owned, Base):
    __tablename__ = "clients"
    __table_args__ = (UniqueConstraint("group_id", "name"),)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="SET NULL"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(160))
    client_code: Mapped[str] = mapped_column(String(64), default="")
    notes: Mapped[str] = mapped_column(Text, default="")


class WireguardSite(Owned, Base):
    __tablename__ = "wireguard_sites"
    __table_args__ = (UniqueConstraint("group_id", "name"),)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(120))
    interface_name: Mapped[str] = mapped_column(String(15), default="uplinko0")
    endpoint: Mapped[str] = mapped_column(String(255), default="")
    listen_port: Mapped[int | None]
    server_public_key: Mapped[str] = mapped_column(String(44), default="")
    tunnel_address: Mapped[str] = mapped_column(String(64), default="")


class WireguardPeer(Owned, Base):
    __tablename__ = "wireguard_peers"
    site_id: Mapped[int] = mapped_column(ForeignKey("wireguard_sites.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    public_key: Mapped[str] = mapped_column(String(44), unique=True)
    endpoint: Mapped[str] = mapped_column(String(255), default="")
    allowed_ips: Mapped[list[Any]] = mapped_column(default=list)
    tunnel_address: Mapped[str] = mapped_column(String(64), default="")
    persistent_keepalive: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(10), default="UNKNOWN")
    last_handshake: Mapped[datetime | None]
    rx_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    tx_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    checked_at: Mapped[datetime | None]
    evidence: Mapped[str] = mapped_column(Text, default="")


class NetworkDevice(Owned, Base):
    __tablename__ = "network_devices"
    __table_args__ = (UniqueConstraint("group_id", "name"),)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"))
    device_group_id: Mapped[int | None] = mapped_column(ForeignKey("device_groups.id", ondelete="SET NULL"))
    site_id: Mapped[int | None] = mapped_column(ForeignKey("wireguard_sites.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(120))
    vendor: Mapped[str] = mapped_column(String(20), default="other")  # mikrotik, cisco_ios, cisco_xe, cisco_nxos, huawei_vrp, huawei_olt, vsol_olt, other
    device_type: Mapped[str] = mapped_column(String(20), default="other")  # router, switch, olt, other
    mgmt_address: Mapped[str | None] = mapped_column(String(64))
    access_method: Mapped[str] = mapped_column(String(12), default="none")  # none, ping, api, api-ssl, ssh, telnet, snmpv1, snmp (v2c), snmpv3
    port: Mapped[int | None]
    polling_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Empty = the group's monitoring settings apply
    poll_interval_seconds: Mapped[int | None]
    timeout_seconds: Mapped[int | None]
    retries: Mapped[int | None]
    snmp_options: Mapped[dict[str, Any]] = mapped_column(default=dict)       # auth, priv, context, profile
    telnet_approved_for: Mapped[str] = mapped_column(String(64), default="")  # the address an administrator approved
    telnet_approved_by: Mapped[str] = mapped_column(String(64), default="")
    host_fingerprint: Mapped[str] = mapped_column(String(128), default="")
    identity: Mapped[str] = mapped_column(String(160), default="")
    model: Mapped[str] = mapped_column(String(160), default="")
    os_version: Mapped[str] = mapped_column(String(160), default="")
    uptime: Mapped[str] = mapped_column(String(80), default="")
    cpu_load: Mapped[float | None] = mapped_column(Float)
    memory_used_pct: Mapped[float | None] = mapped_column(Float)
    health: Mapped[dict[str, Any]] = mapped_column(default=dict)  # temperature, serial, profile, onts_online, ...
    measured_at: Mapped[datetime | None]
    neighbors: Mapped[list[Any]] = mapped_column(default=list)
    collect_warnings: Mapped[list[Any]] = mapped_column(default=list)
    bridges: Mapped[list[Any]] = mapped_column(default=list)
    arp: Mapped[list[Any]] = mapped_column(default=list)
    route_checks: Mapped[dict[str, Any]] = mapped_column(default=dict)  # LAN prefix -> {present, was_present, via}
    status: Mapped[str] = mapped_column(String(10), default="UNKNOWN")
    status_evidence: Mapped[str] = mapped_column(Text, default="Never checked")
    status_checked_at: Mapped[datetime | None]
    collected_at: Mapped[datetime | None]
    interfaces: Mapped[list["DeviceInterface"]] = relationship(cascade="all, delete-orphan", passive_deletes=True)


class DeviceCredential(Owned, Base):
    __tablename__ = "device_credentials"
    device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"), unique=True)
    username: Mapped[str] = mapped_column(String(120), default="")
    secret_enc: Mapped[str] = mapped_column(Text)  # password or SNMP community, Fernet-encrypted
    privacy_enc: Mapped[str] = mapped_column(Text, default="")  # SNMPv3 encryption password, Fernet-encrypted


class DeviceInterface(Owned, Base):
    __tablename__ = "device_interfaces"
    __table_args__ = (UniqueConstraint("device_id", "name"),)
    device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(40), default="")
    description: Mapped[str] = mapped_column(String(255), default="")
    mac: Mapped[str] = mapped_column(String(32), default="")
    admin_up: Mapped[bool | None]
    oper_up: Mapped[bool | None]
    vlans: Mapped[list[Any]] = mapped_column(default=list)
    counters: Mapped[dict[str, Any]] = mapped_column(default=dict)
    counter_bits: Mapped[int] = mapped_column(Integer, default=64)
    speed_bps: Mapped[int | None] = mapped_column(BigInteger)
    rx_bps: Mapped[int | None] = mapped_column(BigInteger)  # average between the last two readings
    tx_bps: Mapped[int | None] = mapped_column(BigInteger)
    discards_added: Mapped[int] = mapped_column(BigInteger, default=0)
    sample_counters: Mapped[dict[str, Any]] = mapped_column(default=dict)  # counters at the last stored sample
    sampled_at: Mapped[datetime | None]
    errors_added: Mapped[int] = mapped_column(BigInteger, default=0)  # since the previous reading
    seen_at: Mapped[datetime | None]


class Vlan(Owned, Base):
    __tablename__ = "vlans"
    __table_args__ = (UniqueConstraint("group_id", "device_id", "vid", postgresql_nulls_not_distinct=True),
                      CheckConstraint("vid BETWEEN 1 AND 4094", name="vid_range"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"))
    vid: Mapped[int]
    name: Mapped[str] = mapped_column(String(120), default="")


class IpAddress(Owned, Base):
    __tablename__ = "ip_addresses"
    __table_args__ = (UniqueConstraint("device_id", "address", "interface_name"),)
    device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"))
    interface_name: Mapped[str] = mapped_column(String(120), default="")
    address: Mapped[str] = mapped_column(String(64))


class IpPrefix(Owned, Base):
    """Routes read from a device (static, connected and default; never the full BGP table)."""
    __tablename__ = "ip_prefixes"
    device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"), index=True)
    prefix: Mapped[str] = mapped_column(String(64))
    next_hop: Mapped[str] = mapped_column(String(160), default="")
    protocol: Mapped[str] = mapped_column(String(20), default="")
    active: Mapped[bool | None]


class Lan(Owned, Base):
    __tablename__ = "lans"
    __table_args__ = (UniqueConstraint("group_id", "cidr"),)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(120), default="")
    cidr: Mapped[str] = mapped_column(String(64))


# ---------------------------------------------------------------- transmissions
class Transmission(Owned, Base):
    __tablename__ = "transmissions"
    __table_args__ = (UniqueConstraint("client_id", "name"),)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120), default="Main")
    notes: Mapped[str] = mapped_column(Text, default="")
    is_complete: Mapped[bool] = mapped_column(Boolean, default=False)
    client: Mapped[Client] = relationship(lazy="joined")
    paths: Mapped[list["TransmissionPath"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="TransmissionPath.kind.desc()", lazy="selectin")


class TransmissionPath(Owned, Base):
    __tablename__ = "transmission_paths"
    __table_args__ = (UniqueConstraint("transmission_id", "kind"),
                      CheckConstraint("kind IN ('primary','backup')", name="kind"))
    transmission_id: Mapped[int] = mapped_column(ForeignKey("transmissions.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10))
    vlan_vid: Mapped[int | None]
    lan_cidr: Mapped[str] = mapped_column(String(64), default="")
    lan_probe_ip: Mapped[str] = mapped_column(String(64), default="")
    next_hop: Mapped[str] = mapped_column(String(160), default="")
    is_complete: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10), default="UNVERIFIED")
    confidence: Mapped[str] = mapped_column(String(10), default="low")  # high, medium, low
    failed_at: Mapped[str] = mapped_column(String(300), default="")     # device and port where evidence shows the failure
    last_healthy_at: Mapped[datetime | None]
    status_evidence: Mapped[list[Any]] = mapped_column(default=list)
    verification_evidence: Mapped[list[Any]] = mapped_column(default=list)
    status_checked_at: Mapped[datetime | None]
    hops: Mapped[list["TransmissionHop"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="TransmissionHop.position", lazy="selectin")
    relationships: Mapped[list["PathRelationship"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, order_by="PathRelationship.position", lazy="selectin")


class TransmissionHop(Owned, Base):
    __tablename__ = "transmission_hops"
    __table_args__ = (UniqueConstraint("path_id", "position"),)
    path_id: Mapped[int] = mapped_column(ForeignKey("transmission_paths.id", ondelete="CASCADE"))
    position: Mapped[int]
    device_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", ondelete="RESTRICT"), index=True)
    is_unknown: Mapped[bool] = mapped_column(Boolean, default=False)
    ingress_interface: Mapped[str] = mapped_column(String(120), default="")
    egress_interface: Mapped[str] = mapped_column(String(120), default="")
    device: Mapped[NetworkDevice | None] = relationship(lazy="joined")


class PathRelationship(Owned, Base):
    """One edge between adjacent hops. The topology engine draws these rows and nothing else."""
    __tablename__ = "path_relationships"
    path_id: Mapped[int] = mapped_column(ForeignKey("transmission_paths.id", ondelete="CASCADE"), index=True)
    position: Mapped[int]
    from_position: Mapped[int]
    to_position: Mapped[int]
    relation: Mapped[str] = mapped_column(String(10), default="link")  # link, gap
    evidence: Mapped[str] = mapped_column(Text, default="")


# ---------------------------------------------------------------- monitoring
class MonitoringCheck(Owned, Base):
    __tablename__ = "monitoring_checks"
    __table_args__ = (UniqueConstraint("target_type", "target_id", "check_type"),)
    target_type: Mapped[str] = mapped_column(String(20))  # device, interface, peer, path
    target_id: Mapped[int]
    target_name: Mapped[str] = mapped_column(String(255), default="")
    check_type: Mapped[str] = mapped_column(String(30))
    state: Mapped[str] = mapped_column(String(10), default="UNKNOWN")
    evidence: Mapped[str] = mapped_column(Text, default="")
    last_checked_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]
    last_failure_at: Mapped[datetime | None]
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)


class MonitoringEvent(Owned, Base):
    __tablename__ = "monitoring_events"
    __table_args__ = (Index("ix_monitoring_events_group_created", "group_id", "created_at"),)
    target_type: Mapped[str] = mapped_column(String(20))
    target_id: Mapped[int]
    target_name: Mapped[str] = mapped_column(String(255), default="")
    check_type: Mapped[str] = mapped_column(String(30))
    old_state: Mapped[str] = mapped_column(String(10))
    new_state: Mapped[str] = mapped_column(String(10))
    is_recovery: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence: Mapped[str] = mapped_column(Text, default="")


class StatusHistory(Owned, Base):
    """One row per period in which a target kept the same status. Never overwritten."""
    __tablename__ = "status_history"
    __table_args__ = (Index("ix_status_history_target", "target_type", "target_id", "started_at"),)
    target_type: Mapped[str] = mapped_column(String(20))
    target_id: Mapped[int]
    target_name: Mapped[str] = mapped_column(String(255), default="")
    state: Mapped[str] = mapped_column(String(10))
    evidence: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]


class Alert(Owned, Base):
    """One row per problem from detection to recovery. The partial unique index makes duplicates impossible."""
    __tablename__ = "alerts"
    __table_args__ = (
        Index("uq_alerts_open", "target_type", "target_id", "event_type", unique=True, postgresql_where=text("recovered_at IS NULL")),
        Index("ix_alerts_group_detected", "group_id", "detected_at"))
    event_type: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10))  # critical, major, minor
    target_type: Mapped[str] = mapped_column(String(20))
    target_id: Mapped[int]
    target_name: Mapped[str] = mapped_column(String(300), default="")
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"))
    transmission_id: Mapped[int | None] = mapped_column(ForeignKey("transmissions.id", ondelete="SET NULL"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", ondelete="SET NULL"))
    summary: Mapped[str] = mapped_column(String(300), default="")
    evidence: Mapped[str] = mapped_column(Text, default="")
    affected: Mapped[list[Any]] = mapped_column(default=list)  # client names that use the target
    detected_at: Mapped[datetime] = mapped_column(default=now)
    last_seen_at: Mapped[datetime] = mapped_column(default=now)
    checks_seen: Mapped[int] = mapped_column(Integer, default=1)
    last_healthy_at: Mapped[datetime | None]
    recovered_at: Mapped[datetime | None]
    recovery_evidence: Mapped[str] = mapped_column(Text, default="")
    acknowledged_at: Mapped[datetime | None]
    acknowledged_by: Mapped[str] = mapped_column(String(64), default="")
    note: Mapped[str] = mapped_column(Text, default="")


class FailoverAssessment(Owned, Base):
    """Result of checking the backup path at the moment the primary path failed or recovered."""
    __tablename__ = "failover_assessments"
    transmission_id: Mapped[int] = mapped_column(ForeignKey("transmissions.id", ondelete="CASCADE"), index=True)
    primary_state: Mapped[str] = mapped_column(String(10))
    backup_state: Mapped[str] = mapped_column(String(10))
    headline: Mapped[str] = mapped_column(String(300), default="")
    action: Mapped[str] = mapped_column(Text, default="")
    primary_evidence: Mapped[list[Any]] = mapped_column(default=list)
    backup_evidence: Mapped[list[Any]] = mapped_column(default=list)
    backup_checked_live: Mapped[bool] = mapped_column(Boolean, default=False)


class MonitoringConfig(Owned, Base):
    __tablename__ = "monitoring_configs"
    __table_args__ = (UniqueConstraint("group_id"),)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    poll_interval_seconds: Mapped[int] = mapped_column(default=60)
    full_collect_every: Mapped[int] = mapped_column(default=15)
    timeout_seconds: Mapped[int] = mapped_column(default=15)
    retries: Mapped[int] = mapped_column(default=1)
    down_after_failures: Mapped[int] = mapped_column(default=3)
    lan_test_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    wg_handshake_max_age: Mapped[int] = mapped_column(default=180)
    history_interval_seconds: Mapped[int] = mapped_column(default=300)  # distance between stored measurements
    renew_reminder_days: Mapped[int] = mapped_column(default=30)

    @property
    def stale_after(self) -> int:
        return max(self.poll_interval_seconds * 5, 300)


# ---------------------------------------------------------------- service checks, certificates, measurements
class ServiceCheck(Owned, Base):
    """A test of one address from this server: ICMP, TCP, HTTP, HTTPS, TLS, DNS or NTP."""
    __tablename__ = "service_checks"
    __table_args__ = (UniqueConstraint("group_id", "name"),)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(8))
    host: Mapped[str] = mapped_column(String(255))
    port: Mapped[int | None]
    options: Mapped[dict[str, Any]] = mapped_column(default=dict)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", ondelete="SET NULL"), index=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_seconds: Mapped[int] = mapped_column(default=300)
    timeout_seconds: Mapped[int] = mapped_column(default=10)
    down_after_failures: Mapped[int] = mapped_column(default=3)
    state: Mapped[str] = mapped_column(String(10), default="UNKNOWN")
    evidence: Mapped[str] = mapped_column(Text, default="Never checked")
    response_ms: Mapped[float | None] = mapped_column(Float)
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)
    last_checked_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]


class Certificate(Owned, Base):
    """One row for each certificate ever seen on an address, so that renewals stay visible."""
    __tablename__ = "certificates"
    __table_args__ = (UniqueConstraint("group_id", "host", "port", "fingerprint"),)
    check_id: Mapped[int | None] = mapped_column(ForeignKey("service_checks.id", ondelete="SET NULL"), index=True)
    host: Mapped[str] = mapped_column(String(255))
    port: Mapped[int]
    fingerprint: Mapped[str] = mapped_column(String(64))  # SHA-256
    subject: Mapped[str] = mapped_column(String(500), default="")
    issuer: Mapped[str] = mapped_column(String(500), default="")
    serial: Mapped[str] = mapped_column(String(80), default="")
    sans: Mapped[list[Any]] = mapped_column(default=list)
    not_before: Mapped[datetime]
    not_after: Mapped[datetime]
    key: Mapped[str] = mapped_column(String(40), default="")  # RSA 2048, EC secp256r1
    signature: Mapped[str] = mapped_column(String(40), default="")
    self_signed: Mapped[bool] = mapped_column(Boolean, default=False)
    chain: Mapped[list[Any]] = mapped_column(default=list)
    chain_ok: Mapped[bool | None]
    chain_error: Mapped[str] = mapped_column(String(300), default="")
    hostname_ok: Mapped[bool | None]
    protocols: Mapped[dict[str, Any]] = mapped_column(default=dict)  # TLS 1.0..1.3 -> accepted
    weak_ciphers: Mapped[list[Any]] = mapped_column(default=list)
    grade: Mapped[str] = mapped_column(String(12), default="")  # good, acceptable, weak
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    first_seen_at: Mapped[datetime] = mapped_column(default=now)
    last_seen_at: Mapped[datetime] = mapped_column(default=now)


class Sample:
    """Compact base for time series: no editing history, only what a chart needs."""
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(default=now)


class InterfaceSample(Sample, Base):
    """Keyed by device and interface name, so that history survives an interface that disappears for a while."""
    __tablename__ = "interface_samples"
    __table_args__ = (Index("ix_interface_samples_series", "device_id", "interface_name", "at"), Index("ix_interface_samples_at", "at"))
    device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"))
    interface_name: Mapped[str] = mapped_column(String(120))
    seconds: Mapped[int]
    oper_up: Mapped[bool | None]
    rx_bps: Mapped[int | None] = mapped_column(BigInteger)
    tx_bps: Mapped[int | None] = mapped_column(BigInteger)
    errors: Mapped[int | None] = mapped_column(BigInteger)    # added within the period, both directions
    discards: Mapped[int | None] = mapped_column(BigInteger)


class Measurement(Sample, Base):
    __tablename__ = "measurements"
    __table_args__ = (Index("ix_measurements_series", "target_type", "target_id", "metric", "at"), Index("ix_measurements_at", "at"))
    target_type: Mapped[str] = mapped_column(String(10))  # device, check
    target_id: Mapped[int]
    metric: Mapped[str] = mapped_column(String(30))
    value: Mapped[float] = mapped_column(Float)


class CollectionJob(Base):
    """The schedule. A target has one row, and a lease on that row, so it is never collected twice at the same time."""
    __tablename__ = "collection_jobs"
    __table_args__ = (UniqueConstraint("target_type", "target_id"), Index("ix_collection_jobs_next", "next_run_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    target_type: Mapped[str] = mapped_column(String(10))  # device, check
    target_id: Mapped[int]
    interval_seconds: Mapped[int] = mapped_column(default=60)
    next_run_at: Mapped[datetime | None]                   # empty = only on request
    lease_owner: Mapped[str] = mapped_column(String(80), default="")
    lease_until: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]
    last_error: Mapped[str] = mapped_column(Text, default="")
    duration_ms: Mapped[int | None]
    runs: Mapped[int] = mapped_column(default=0)
    consecutive_failures: Mapped[int] = mapped_column(default=0)


class SyslogMessage(Sample, Base):
    __tablename__ = "syslog_messages"
    __table_args__ = (Index("ix_syslog_messages_group_id_id", "group_id", "id"), Index("ix_syslog_messages_device", "device_id", "id"), Index("ix_syslog_messages_at", "at"))
    device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"))
    source_ip: Mapped[str] = mapped_column(String(64))
    reported_at: Mapped[str] = mapped_column(String(40), default="")  # the device's own clock, as sent
    facility: Mapped[str] = mapped_column(String(12), default="")
    severity: Mapped[int] = mapped_column(Integer, default=6)          # 0 emergency .. 7 debug
    program: Mapped[str] = mapped_column(String(80), default="")
    message: Mapped[str] = mapped_column(Text)


# ---------------------------------------------------------------- client information
class NetworkService(Owned, Base):
    __tablename__ = "network_services"
    __table_args__ = (UniqueConstraint("group_id", "name"),)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(60), default="")
    address: Mapped[str] = mapped_column(String(255), default="")
    port: Mapped[str] = mapped_column(String(60), default="")
    lan_id: Mapped[int | None] = mapped_column(ForeignKey("lans.id", ondelete="SET NULL"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", ondelete="SET NULL"))
    notes: Mapped[str] = mapped_column(Text, default="")


class Note(Owned, Base):
    __tablename__ = "notes"
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[Any]] = mapped_column(default=list)
    private: Mapped[bool] = mapped_column(Boolean, default=False)  # only the owner; enforced by a database policy, for administrators too
    scope: Mapped[str] = mapped_column(String(12), default="network")       # personal, organization, network
    category: Mapped[str] = mapped_column(String(40), default="")           # preference, employee, project ... chosen by the agent, one spelling for each
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", ondelete="SET NULL"))


class Document(Owned, Base):
    """Stored in the database, so that isolation and backups cover files as well."""
    __tablename__ = "documents"
    filename: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    text_content: Mapped[str] = mapped_column(Text, default="", deferred=True)  # searchable text, if the format has any
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))


class Secret(Owned, Base):
    """Encrypted store for keys and passwords. Only its name and type ever appear in lists, logs, searches or AI answers."""
    __tablename__ = "secrets"
    __table_args__ = (UniqueConstraint("group_id", "name"),)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(40), default="password")
    username: Mapped[str] = mapped_column(String(160), default="")
    secret_enc: Mapped[str] = mapped_column(Text)
    last_viewed_at: Mapped[datetime | None]


class Incident(Owned, Base):
    __tablename__ = "incidents"
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")       # open, investigating, resolved
    severity: Mapped[str] = mapped_column(String(10), default="minor")     # critical, major, minor
    occurred_at: Mapped[datetime] = mapped_column(default=now)
    resolved_at: Mapped[datetime | None]
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", ondelete="SET NULL"))
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("alerts.id", ondelete="SET NULL"))


class IncidentUpdate(Owned, Base):
    __tablename__ = "incident_updates"
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text)
    author: Mapped[str] = mapped_column(String(64), default="")


class Reminder(Owned, Base):
    __tablename__ = "reminders"
    __table_args__ = (Index("ix_reminders_status_due", "status", "due_at"),)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(40), default="task")
    due_at: Mapped[datetime]
    repeat: Mapped[str] = mapped_column(String(10), default="none")        # none, daily, weekly, monthly, yearly
    repeat_day: Mapped[int | None]                                          # keeps the 31st through short months
    status: Mapped[str] = mapped_column(String(10), default="pending")     # pending, due, done, cancelled
    completed_at: Mapped[datetime | None]
    completed_by: Mapped[str] = mapped_column(String(64), default="")
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", ondelete="SET NULL"))
    incident_id: Mapped[int | None] = mapped_column(ForeignKey("incidents.id", ondelete="SET NULL"))
    private: Mapped[bool] = mapped_column(Boolean, default=False)


class ReminderNotification(Owned, Base):
    __tablename__ = "reminder_notifications"
    reminder_id: Mapped[int] = mapped_column(ForeignKey("reminders.id", ondelete="CASCADE"), index=True)
    due_at: Mapped[datetime]
    text: Mapped[str] = mapped_column(String(300))
    seen_at: Mapped[datetime | None]
    seen_by: Mapped[str] = mapped_column(String(64), default="")
    private: Mapped[bool] = mapped_column(Boolean, default=False)


class Conversation(Owned, Base):
    """A saved chat with the assistant. Only the person who had it can read it."""
    __tablename__ = "conversations"
    title: Mapped[str] = mapped_column(String(200))


class AgentTask(Owned, Base):
    """One instruction to the agent, from the words to the result. Only the person who gave it can read it (database policy)."""
    __tablename__ = "agent_tasks"
    __table_args__ = (Index("ix_agent_tasks_status_id", "status", "id"), Index("ix_agent_tasks_owner_id_id", "owner_id", "id"))
    group_id: Mapped[int | None] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)  # empty: a conversation before any network exists
    instruction: Mapped[str] = mapped_column(Text)                          # never contains the passwords that were in it
    sealed: Mapped[str] = mapped_column(Text, default="", deferred=True)    # those passwords, encrypted, until the task has put them in place
    status: Mapped[str] = mapped_column(String(10), default="pending")      # pending, running; answered = talk or a question, nothing was done; completed, partial, failed = work
    kind: Mapped[str] = mapped_column(String(12), default="")               # chat, question, collect, store, monitor, refuse, workflow ...
    steps: Mapped[list[Any]] = mapped_column(default=list)                  # {text, state, detail}
    plan: Mapped[list[Any]] = mapped_column(default=list)                   # what the agent decided to do: {tool, args, by, state, result}
    pending: Mapped[dict[str, Any]] = mapped_column(default=dict)           # a question that is still open, and what happens after the answer
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    answer: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[dict[str, Any]] = mapped_column(default=dict)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    attempts: Mapped[int] = mapped_column(default=0)
    lane: Mapped[str] = mapped_column(String(8), default="work")            # long: it reads devices for minutes, so other work of the same person may run beside it
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    lease_until: Mapped[datetime | None]


class AgentMessage(Owned, Base):
    """One message of a conversation and its answer. It is no job: nothing takes it up, nothing waits for it, and it never appears among the tasks.

    If the words ask for real work, a task is created for it and task_id says which. Only the person who wrote it can read it (database policy)."""
    __tablename__ = "agent_messages"
    __table_args__ = (Index("ix_agent_messages_owner_id_id", "owner_id", "id"),)
    group_id: Mapped[int | None] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    instruction: Mapped[str] = mapped_column(Text)                          # never contains the passwords that were in it
    status: Mapped[str] = mapped_column(String(10), default="answering")    # answering, answered, failed, cancelled; task = handed over
    kind: Mapped[str] = mapped_column(String(12), default="")               # chat, question, keep, task
    answer: Mapped[str] = mapped_column(Text, default="")
    pending: Mapped[dict[str, Any]] = mapped_column(default=dict)           # a question that is still open
    result: Mapped[dict[str, Any]] = mapped_column(default=dict)            # sources, choices, and the measured times
    task_id: Mapped[int | None] = mapped_column(ForeignKey("agent_tasks.id", ondelete="CASCADE"), index=True)
    finished_at: Mapped[datetime | None]


class DeviceGroup(Owned, Base):
    """A group inside a network: Organization, site, network, group, device."""
    __tablename__ = "device_groups"
    name: Mapped[str] = mapped_column(String(160))
    code: Mapped[str] = mapped_column(String(64), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id", ondelete="SET NULL"))
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="SET NULL"))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("device_groups.id", ondelete="SET NULL"))


class Embedding(Owned, Base):
    """The meaning of a note or a part of a document as numbers, made by a model on this server. Search finds related words with it."""
    __tablename__ = "embeddings"
    __table_args__ = (UniqueConstraint("kind", "object_id", "part"),)
    kind: Mapped[str] = mapped_column(String(12))                           # note, document
    object_id: Mapped[int]
    part: Mapped[int] = mapped_column(default=0)
    content_hash: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(120))
    vector: Mapped[bytes] = mapped_column(LargeBinary)                      # float32, length 1
    private: Mapped[bool] = mapped_column(Boolean, default=False)


class DeviceLink(Owned, Base):
    """A connection between two devices, or the recorded backup of a device. One that ends keeps its row, with the time."""
    __tablename__ = "device_links"
    __table_args__ = (Index("ix_device_links_device_id", "device_id"), Index("ix_device_links_other_id", "other_id"))
    kind: Mapped[str] = mapped_column(String(8), default="link")            # link, backup
    device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"))
    interface: Mapped[str] = mapped_column(String(120), default="")
    other_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", ondelete="SET NULL"))
    other_name: Mapped[str] = mapped_column(String(300), default="")
    other_interface: Mapped[str] = mapped_column(String(120), default="")
    protocol: Mapped[str] = mapped_column(String(12), default="")           # lldp, cdp, mndp; empty = somebody said so
    first_seen_at: Mapped[datetime] = mapped_column(default=now)
    last_seen_at: Mapped[datetime] = mapped_column(default=now)
    ended_at: Mapped[datetime | None]


class ConversationMessage(Owned, Base):
    __tablename__ = "conversation_messages"
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    tools: Mapped[list[Any]] = mapped_column(default=list)


class SystemSetting(Stamped, Base):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(60), unique=True)
    value: Mapped[dict[str, Any]]


# ---------------------------------------------------------------- learning
class VoiceSession(Owned, Base):
    __tablename__ = "voice_sessions"
    status: Mapped[str] = mapped_column(String(16), default="transcribed")  # transcribed, extracted, saved
    language: Mapped[str] = mapped_column(String(10), default="")
    language_probability: Mapped[float | None] = mapped_column(Float)
    model: Mapped[str] = mapped_column(String(60), default="")
    audio_path: Mapped[str | None] = mapped_column(String(255))


class VoiceTranscription(Owned, Base):
    __tablename__ = "voice_transcriptions"
    session_id: Mapped[int] = mapped_column(ForeignKey("voice_sessions.id", ondelete="CASCADE"), index=True)
    raw_text: Mapped[str] = mapped_column(Text)
    corrected_text: Mapped[str] = mapped_column(Text, default="")
    extraction: Mapped[dict[str, Any] | None]


class ImportJob(Owned, Base):
    __tablename__ = "import_jobs"
    filename: Mapped[str] = mapped_column(String(255))
    sheet: Mapped[str] = mapped_column(String(80), default="")
    kind: Mapped[str] = mapped_column(String(16), default="transmissions")  # transmissions, devices
    status: Mapped[str] = mapped_column(String(16), default="preview")  # preview, committed, failed
    total_rows: Mapped[int] = mapped_column(default=0)
    valid_rows: Mapped[int] = mapped_column(default=0)
    imported_rows: Mapped[int] = mapped_column(default=0)
    skipped_rows: Mapped[int] = mapped_column(default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    rows: Mapped[list[Any]] = mapped_column(default=list)
    committed_at: Mapped[datetime | None]


class ImportError_(Owned, Base):
    __tablename__ = "import_errors"
    job_id: Mapped[int] = mapped_column(ForeignKey("import_jobs.id", ondelete="CASCADE"), index=True)
    row_number: Mapped[int]
    level: Mapped[str] = mapped_column(String(10))
    field: Mapped[str] = mapped_column(String(60), default="")
    message: Mapped[str] = mapped_column(Text)


class TopologySnapshot(Owned, Base):
    __tablename__ = "topology_snapshots"
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    label: Mapped[str] = mapped_column(String(160), default="")
    graph: Mapped[dict[str, Any]]


class AuditLog(Stamped, Base):
    """Append-only: the application role has no UPDATE or DELETE right on this table."""
    __tablename__ = "audit_logs"
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    username: Mapped[str] = mapped_column(String(64), default="")
    group_id: Mapped[int | None] = mapped_column(Integer, index=True)
    tenant_id: Mapped[int | None] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(60))
    object_type: Mapped[str] = mapped_column(String(60), default="")
    object_id: Mapped[int | None]
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


__all__ = [n for n, v in list(globals().items())
           if isinstance(v, type) and issubclass(v, Base)] + ["now", "Owned", "VERIFICATION", "STATUSES"]
