"""TransmissionDraft: the one shape that Excel, voice and the manual form all produce."""
import re

from pydantic import BaseModel, Field, field_validator

UNKNOWN_HOP = "?"


class HopDraft(BaseModel):
    device: str = Field(max_length=120)          # "?" marks a hop the user knows exists but cannot name
    ingress: str = Field("", max_length=120)
    egress: str = Field("", max_length=120)

    @field_validator("device", "ingress", "egress")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


class PathDraft(BaseModel):
    hops: list[HopDraft] = Field(default_factory=list, max_length=40)
    vlan: int | None = None
    lan: str = Field("", max_length=64)
    probe_ip: str = Field("", max_length=64)
    next_hop: str = Field("", max_length=160)

    def is_empty(self) -> bool:
        return not (self.hops or self.vlan or self.lan or self.next_hop)


class TransmissionDraft(BaseModel):
    client: str = Field("", max_length=160)
    name: str = Field("Main", max_length=120)          # a client can have several transmissions
    organization: str = Field("", max_length=160)
    client_code: str = Field("", max_length=64)
    location: str = Field("", max_length=120)
    primary: PathDraft = Field(default_factory=PathDraft)
    backup: PathDraft = Field(default_factory=PathDraft)
    notes: str = Field("", max_length=4000)
    custom: dict[str, str] = Field(default_factory=dict)
    new_devices: list[str] = Field(default_factory=list, max_length=80)  # names the user confirmed are new, not typos

    @field_validator("custom")
    @classmethod
    def _fields(cls, v: dict[str, str]) -> dict[str, str]:
        from ..schemas.api import _custom
        return _custom(v)


class Issue(BaseModel):
    level: str          # error blocks saving; question needs an answer; warning is information
    field: str
    message: str
    options: list[str] = Field(default_factory=list)


_NUM = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
        "nine": "9", "ten": "10"}


def norm(name: str) -> str:
    """'MikroTik One', 'mikrotik-1' and 'MIKROTIK_01' compare equal."""
    words = re.findall(r"[^\W\d_]+|\d+", name.lower())
    return "".join(str(int(w)) if w.isdigit() else _NUM.get(w, w) for w in words)
