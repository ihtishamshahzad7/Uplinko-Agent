# Release notes

## 1.1.0 (2026-12-27)

One central server for many clients. Upgrading from 1.0.0 keeps all data; existing groups become your own team's networks.

**Client accounts**
- The administrator creates, edits, suspends, disables and deletes accounts, sets permissions and limits, resets passwords and sees the activity
- Each client signs in with a browser and gets a separate workspace, enforced in the API and again by PostgreSQL row-level security on the account and the network
- Clients request management addresses; the server contacts them only after the administrator's approval

**Workspace**
- Notes, documents, incidents, network services, interfaces entered by hand, and own fields on every record
- Encrypted store for WireGuard keys and passwords, never given to the AI, searches, logs or exports
- Reminders that the server processes by itself, with repeat, ownership, status and notification history
- The assistant answers from notes, documents, incidents, reminders and missing information too (23 tools). Chats are saved per person, with a retention time and an off switch

**Server**
- One published port. `http://` on that port is redirected to HTTPS. A second port exists only with `--http-port` or `--domain`
- New installer options `--port` and `--bind`

## Server V1.0.0 (2026-12-27)

First complete server release. It replaces the preview build of the same day; a database from that build is migrated automatically.

**Monitoring**
- Paths are judged as a whole and get one of six states: HEALTHY, DEGRADED, DOWN, UNKNOWN, STALE, UNVERIFIED, with confidence, evidence and the place of the failure
- When a primary path fails, every device on the backup path is read again at once and the result is recorded
- Alerts with severity, affected clients, acknowledgement and recovery; one alert per problem
- Status history, "what changed since it was last healthy", and settings per group

**Records**
- Several named transmissions per client, organizations, source of every record (file, sheet, row or voice session)
- Import of files with any column names, any sheet, and device inventories; VLAN and port conflicts are pointed out

**Devices**
- MikroTik: bridges, ARP, counters, exact lookup of client routes; Cisco: counters and route lookup; SNMPv3 with encryption; VLANs over SNMP

**Server**
- Pages for alerts, primary and backup, MikroTik, Cisco, organizations, event history, settings, server health, backup and restore
- Operator role, permissions, trusted certificates through `--domain`, `benchmark` command

**Fixed since the preview**
- Installation failed on Ubuntu's Docker 29 because one image was built three times in parallel
- Old SSH algorithms are no longer accepted (Paramiko 5)
