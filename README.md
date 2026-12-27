# Uplinko Agent

A self-hosted network intelligence agent for ISP and enterprise networks. It learns how each client is connected (primary and backup transmission), draws the path, checks it against the real devices, and watches services, certificates and device logs, and answers questions about all of it. One central server serves many clients: each client signs in with a browser at the same address and works in its own separate workspace. Designed by DadaDevourer.

It only reads. There is no code path that changes a router or switch, or moves traffic to a backup link.

## Install on Ubuntu Server 24.04

Recommended: 16 vCPU, 32 GB RAM, 150 GB disk. No GPU needed.

```bash
sudo apt update && sudo apt install -y git
git clone <the address from the green "Code" button of this repository> uplinko-agent
cd uplinko-agent
sudo bash install.sh
```

The installer sets up Docker, PostgreSQL, the application, HTTPS, the AI and speech models (about 6 GB), daily encrypted backups and start at boot. At the end it prints the address and a temporary admin password. It is safe to run again.

Useful options: `--port 8443` (the one port of the whole application, default 443), `--bind 10.0.0.5` (listen on one address only), `--host 10.0.0.5`, `--skip-models`.

With a domain name that points to the server, add `--domain noc.your-domain.com --email you@your-domain.com` for a trusted certificate.

## First steps

1. Sign in as `admin` and set your own password.
2. **Client accounts**: create one for each client and hand over the address, username and generated password. The client enters its own information; you approve the management addresses that the server may contact. See [docs/CLIENT_ACCOUNTS.md](docs/CLIENT_ACCOUNTS.md). Networks that your own team runs go under **Networks**.
3. **From Excel** or **By voice**: record customers and branches with their primary and backup path. Your own column names can be matched during the import.
4. **Devices**: open a device, set its management address and a read-only account, press *Read device now*, then turn on continuous monitoring. Commands for MikroTik and Cisco: [docs/DEVICE_SETUP.md](docs/DEVICE_SETUP.md).
5. **Primary and backup**: see at a glance which customers are protected. **Alerts** shows what needs action.
6. **Ask the agent**: "Azam Fiber ka backup kaam kar raha hai?"

## What a status means

| Path status | Meaning |
|---|---|
| Healthy | Every recorded port on the path is up and nothing contradicts it |
| Degraded | The ports are up, but a VLAN, a route or the end-to-end test shows a problem |
| Down | A recorded port is down, or a device answers neither management nor ping several times in a row |
| Unknown | Monitored, but there is not enough evidence at the moment |
| Stale | The last evidence is too old |
| Unverified | The record is incomplete, or none of its devices is monitored |

Separately, each record is **Learned** (a person gave it), **Unverified** (incomplete) or **Verified** (interfaces and VLAN were found on the devices). The evidence is always shown next to the status.

## Manage it

```bash
sudo uplinko-agent status        # health of every part
sudo uplinko-agent logs worker   # or api, web, db, ollama
sudo uplinko-agent backup
sudo uplinko-agent help
```

## Documentation

- [Protocols, service checks, certificates and logs](docs/PROTOCOLS.md)
- [Client accounts and what a client can do](docs/CLIENT_ACCOUNTS.md)
- [Upload to GitHub, install, upgrade, restore](docs/INSTALL.md)
- [MikroTik, Cisco, SNMP and WireGuard setup](docs/DEVICE_SETUP.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Test report, acceptance test and known limitations](docs/TEST_REPORT.md)
- [Implementation matrix](docs/IMPLEMENTATION_MATRIX.md)
- [Security](SECURITY.md), [dependencies](docs/DEPENDENCIES.md), [API description](docs/openapi.json)
