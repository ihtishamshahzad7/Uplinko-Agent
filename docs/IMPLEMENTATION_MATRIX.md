# Implementation matrix

## 1.1.0: central server for many clients

| Requirement | Where | State |
|---|---|---|
| One address, one port, one web application | `docker-compose.yml`, nginx, `install.sh --port` | complete |
| Accounts: create, generated password, suspend, disable, reset, permissions, activity | Client accounts | complete |
| Clients cannot reach administrator functions | role `client`, `auth/deps.py` | complete, tested on every route |
| Isolation in the API and the database | `tenant_id` on every record, row-level security | complete |
| Organization, sites, devices, interfaces, VLANs, LANs, services, paths, WireGuard peers | workspace pages | complete |
| Excel and CSV, voice | as in 1.0.0, per account | complete |
| Notes, documents, incidents, own fields, change history | Records | complete; text search in plain text and Excel files, not in PDF or Word |
| Encrypted secrets | Secrets | complete |
| Memory and answers from the client's own records | 23 tools, saved chats, retention | complete; answers of the real model not tested |
| Reminders on the server | worker | complete; shown in the web page, no e-mail or SMS |
| Monitoring while clients are signed out | worker | complete |
| Separate desktop program | | not built, as specified |

## 1.0.0

Audit of the preview build against the Server V1 specification, and what was done.

| Feature | Before | Missing work found | Now |
|---|---|---|---|
| Backend | working | alerts, settings, health and backup API | complete |
| Database | 28 tables, group isolation | organizations, permissions, alerts, history, failover checks, settings; one transmission per client | complete, migration `0002` keeps old data |
| AI | 12 of 13 tools useful for single clients | outages, affected clients, backup check, changes since healthy, all groups | 18 tools |
| Voice | complete workflow | usual language as a setting, benchmark command | complete; real model not run yet |
| Excel | fixed template only | column mapping, sheets, device inventory, conflicts, source reference | complete |
| MikroTik | read-only | bridges, ARP, counters, route lookup | complete |
| Cisco | read-only | counters, route lookup; accepted outdated SSH algorithms | complete, modern SSH only |
| SNMP | v2c, no VLANs | v3 with encryption, VLANs, counters | complete |
| WireGuard | handshake, consistency | alerts, use as path evidence, limit per group | complete |
| Topology | per path and group | several transmissions, start and end, confirmed or not, overview map | complete |
| Monitoring | ports only | VLAN, route, end-to-end test, ping cross-check, retries, confidence | complete |
| Primary and backup | two separate states | joint result, immediate backup check, recommended action, history | complete |
| Alerts | none | whole lifecycle | complete |
| Security | strong | permissions, known SSH weakness, restricted backup service | complete |
| Installer | tested with a simulated systemd | parallel build failure, trusted certificate, firewall advice, real systemd and reboot test | complete |

## Open-source projects

| Project | Decision |
|---|---|
| Ollama, Qwen3 8B | integrated as the local AI service |
| Faster-Whisper | integrated as a library |
| Netmiko, NTC templates | integrated for Cisco |
| PySNMP | integrated |
| React Flow | integrated for diagrams |
| FastAPI, SQLAlchemy, Alembic, PostgreSQL, nginx | integrated |
| LibreNMS | optional, over its API |
| NetBox | data model studied, product not installed |
| RouterOS-api | evaluated, not used: the small in-house client can send only listed read commands and also works with RouterOS 6 |
