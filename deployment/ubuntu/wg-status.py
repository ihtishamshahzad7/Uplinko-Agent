#!/usr/bin/env python3
"""Writes WireGuard peer status, without any secret key, to /run/uplinko-wg/status.json. Runs as root from a systemd timer."""
import json
import os
import subprocess
import time


def parse(dump: str) -> list[dict]:
    """'wg show all dump': interface lines have 5 fields and hold the private key; peer lines have 9 and hold the preshared key."""
    peers = []
    for line in dump.splitlines():
        f = line.split("\t")
        if len(f) != 9:
            continue
        iface, public, _psk, endpoint, allowed, handshake, rx, tx, keepalive = f
        peers.append({"interface": iface, "public_key": public, "endpoint": "" if endpoint == "(none)" else endpoint,
                      "allowed_ips": [] if allowed == "(none)" else allowed.split(","), "last_handshake": int(handshake),
                      "rx": int(rx), "tx": int(tx), "keepalive": 0 if keepalive == "off" else int(keepalive)})
    return peers


def main() -> None:
    try:
        out = subprocess.run(["wg", "show", "all", "dump"], capture_output=True, text=True, timeout=10, check=True).stdout
    except (FileNotFoundError, subprocess.SubprocessError):
        out = ""  # WireGuard is not used on this server
    path = os.path.join(os.environ.get("UPLINKO_WG_DIR", "/run/uplinko-wg"), "status.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"generated": int(time.time()), "peers": parse(out)}, f)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)


if __name__ == "__main__":
    main()
