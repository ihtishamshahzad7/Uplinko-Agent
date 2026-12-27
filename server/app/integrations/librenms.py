"""Optional LibreNMS integration (GET requests only). Uplinko Agent works fully without it."""
import httpx

from ..core.config import get_settings


class LibreNMSError(Exception):
    pass


def enabled() -> bool:
    s = get_settings()
    return bool(s.librenms_url and s.librenms_token)


def get(path: str, **params) -> dict:
    s = get_settings()
    if not enabled():
        raise LibreNMSError("LibreNMS is not configured")
    try:
        r = httpx.get(f"{s.librenms_url.rstrip('/')}/api/v0/{path}", params=params, headers={"X-Auth-Token": s.librenms_token},
                      timeout=20, verify=s.librenms_verify_tls)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise LibreNMSError(f"LibreNMS request failed ({type(e).__name__})") from e


def devices() -> list[dict]:
    return [{"id": d.get("device_id"), "hostname": d.get("hostname"), "sysname": d.get("sysName"), "ip": d.get("ip") or d.get("hostname"),
             "os": d.get("os"), "hardware": d.get("hardware"), "version": d.get("version"), "up": str(d.get("status")) in ("1", "True"),
             "status_reason": d.get("status_reason", "")} for d in get("devices").get("devices", [])]


def ports(hostname: str) -> list[dict]:
    from urllib.parse import quote
    return get(f"devices/{quote(hostname, safe='')}/ports", columns="ifName,ifAlias,ifOperStatus,ifAdminStatus").get("ports", [])


def events(limit: int = 100) -> list[dict]:
    return get("logs/eventlog", limit=limit).get("logs", [])
