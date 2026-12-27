# Test report, 1.1.0

Date: 2026-12-27

## Automated tests

| Suite | Result |
|---|---|
| Server (`pytest`, real PostgreSQL 16, real Net-SNMP agent, **mock** routers, **mock** AI) | 158 passed |
| Web pages (`vitest`, **mock** server) | 17 passed |
| Ruff, ShellCheck, TypeScript | no findings |
| `npm audit`, `pip-audit` | no known vulnerabilities |

## Installation tests

Run in an Ubuntu 24.04 system container with its own systemd, from a Git clone, with `install.sh` installing Docker itself.

| Test | Result |
|---|---|
| Clean installation | passed |
| Reboot: all services return, data intact, monitoring continues | passed |
| Installer run again, upgrade with `git pull` and `upgrade.sh` | passed |
| Database migration from the preview build, with existing rows | passed (migration only, not a full server) |
| Backup and restore from the web page, including notes, documents and secrets | passed; command line with 1.0.0 |
| Uninstall keeping data, installation on that data | passed |
| Uninstall with `--delete-data`; backups stay | passed |
| Monitoring process killed: restarted by Docker | passed with 1.0.0, not repeated |
| AI container stopped: monitoring continues | passed with 1.0.0, not repeated |
| Upgrade of an installed 1.0.0 with data; data kept, monitoring continues | passed |
| One published port; `http://` on it is redirected | passed |
| Failed build during an upgrade: old version keeps running | passed |
| `--domain` without a reachable domain: falls back to the self-signed certificate | passed with 1.0.0, not repeated |
| `--domain` with a real domain | **not tested** |
| Primary failure and recovery on the installed server, seen in the browser | passed with 1.0.0 and **mock** routers, not repeated |

## Two clients on the installed server

Two accounts, created by the administrator, used through the API and a browser at one address and port.

| Test | Result |
|---|---|
| First sign-in demands a new password | passed |
| Each client sees only its own network; the other's records are refused | passed |
| Every API route called by one client with the other's ids (automated test) | passed |
| Administrator pages and functions refused for clients | passed |
| Management addresses only requested; overlap with another account reported | passed |
| Reminder processed and devices monitored while everybody was signed out | passed, **mock** routers |
| Suspension ends the open session and refuses the sign-in | passed |
| WireGuard key: not in lists, container logs or a database dump; shown only after the password | passed |
| Phone width of the new pages | passed |

**Not the same as your server:** Docker Hub, huggingface.co and ollama.com are blocked in the test environment. The images python, node, nginx, postgres and ollama were stand-ins built from Ubuntu packages, and Ollama was a mock. `docker-compose.yml` and the Dockerfiles name the official images; pulling them has not been tested here.

## Status by feature

| Feature | Real implementation | Automated tests | Checked with the real thing |
|---|---|---|---|
| Sign-in, roles, group isolation | yes | passed | yes, PostgreSQL |
| Excel and CSV, records, diagrams | yes | passed | yes, browser |
| Alerts, history, primary and backup logic | yes | passed | with mock routers |
| SNMP v2c and v3 | yes | passed | yes, Net-SNMP; no OLT |
| MikroTik | yes | passed, mock with the real wire format | **pending** |
| Cisco | yes | passed, sample command output | **pending** |
| WireGuard status and `wireguard` command | yes | status logic passed | **pending** |
| Qwen3 8B: understanding, quality, speed | yes | workflow passed, mock model | **pending** |
| Faster-Whisper: Urdu, Hindi, English quality, speed | yes | workflow passed, mock model | **pending** |
| LibreNMS | yes | passed, mock | **pending** |

No real network hardware was used. Model `small` is the starting value for speech, not the result of a benchmark.

## Acceptance test on your server

1. `sudo uplinko-agent status`: no `FAIL`.
2. `sudo reboot`: the page returns by itself.
3. `sudo uplinko-agent benchmark`: note seconds and tokens per second. If extraction takes longer than about two minutes, use `OLLAMA_MODEL=qwen3:4b`.
4. Record ten real descriptions. Compare `sudo uplinko-agent test-voice FILE ur` with `WHISPER_MODEL=small`, `medium` and `large-v3-turbo`.
5. Add one MikroTik. *Read device now* must match WinBox (interfaces, VLANs, version).
6. Add one Cisco switch and compare with `show interfaces status` and `show vlan brief`.
7. Record one client with both paths and turn on monitoring. Both become Healthy.
8. On a lab port of the primary path, pull the cable. Expect one alert, "Primary down, backup healthy", within about a minute, and recovery after reconnecting.
9. Remove the VLAN on the lab backup switch. Expect "backup degraded" at the next full reading (*Read device now* speeds it up).
10. Create two client accounts. Sign in as each in a private window: neither sees anything of the other.
11. From outside your network, open the address. Only the application port may answer.

## Known limitations

- Traffic is never switched; the page only recommends the next step.
- Route checks look for the exact LAN prefix. A LAN inside a larger route is shown as "no exact route" and raises no alert.
- On NX-OS, routes to client LANs are not looked up. Huawei and VSOL OLTs are read with SNMP only.
- The end-to-end test needs a MikroTik on the path and a LAN test address. It does not prove which path carried the ping.
- Links between devices are confirmed only if LLDP, CDP or MNDP is enabled.
- Two sites with the same LAN range cannot share one WireGuard interface.
- Documents: up to 10 MB each. Text inside PDF and Word files is not searched.
- Two accounts with the same private address range: the server can reach only one of them at a time by that address. Give such clients different ranges or a NAT.
- No second factor at sign-in.
- Alerts and reminders are shown in the web page; e-mail, SMS and chat are not included.
- One server, no high availability.
