"""Vendor profiles: plain JSON files that name additional read-only values."""
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

OID = re.compile(r"^\d+(\.\d+)+$")
REDUCE = re.compile(r"^(max|avg|sum|count|first|count=-?\d+)$")


def check(d: dict[str, Any]) -> dict[str, Any]:
    for part in ("scalars", "tables"):
        for name, spec in d.setdefault(part, {}).items():
            if not re.fullmatch(r"[a-z_]{1,30}", name) or not OID.match(spec["oid"]):
                raise ValueError(f"{part} {name}: invalid name or OID")
            if part == "tables" and not REDUCE.match(spec["reduce"]):
                raise ValueError(f"{name}: invalid reduce")
    if not d["name"] or not all(OID.match(o) for o in d["sys_object_id"]):
        raise ValueError("name or sys_object_id is invalid")
    return d


@lru_cache
def profiles() -> dict[str, dict[str, Any]]:
    return {p.stem: check(json.loads(p.read_text())) for p in sorted((Path(__file__).parent / "profile_files").glob("*.json"))}


def select(sys_object_id: str, chosen: str = "") -> tuple[str, dict[str, Any] | None]:
    if chosen in profiles():
        return chosen, profiles()[chosen]
    hits = [(len(o), k) for k, p in profiles().items() for o in p["sys_object_id"] if (sys_object_id + ".").startswith(o + ".")]
    key = max(hits)[1] if hits else ""
    return key, profiles().get(key)


def reduce(how: str, values: list[Any]) -> Any:
    if how == "count":
        return len(values)
    if how.startswith("count="):
        return sum(str(v) == how[6:] for v in values)
    if how == "first":
        return next((str(v).strip() for v in values if str(v).strip()), None)
    nums = [float(v) for v in values if str(v).lstrip("-").isdigit()]
    if not nums:
        return None
    return {"max": max, "sum": sum, "avg": lambda x: sum(x) / len(x)}[how](nums)
