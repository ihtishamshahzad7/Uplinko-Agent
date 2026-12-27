# Release notes

## 1.3.1 (2026-12-27)

Four corrections, no new features. No change to the database structure, and no stored data is changed by the upgrade.

- **Secrets:** passwords, keys, SNMP communities and tokens are removed before text reaches the AI, the search, chat histories or logs. Uploading a file that contains some gives a warning. `sudo uplinko-agent redact-secrets` reports what older versions stored; with `--apply` it cleans it, after a verified backup
- **Spoken secrets:** removed from the transcript, with a warning; the recording is deleted
- **"Saved" is true:** "Remember that …" in the chat is stored by the server and confirmed only after it was read back from the database. The model can no longer claim that it saved something
- **AI in its own process:** the new container `ai` answers AI and speech requests one after the other and in turn between users, with a limit for each. Other pages and monitoring do not wait for it
- `sudo uplinko-agent verify-backup` restores the newest backup into a temporary database and compares it. `upgrade.sh` does this before it changes anything
- Search words no longer appear in the access logs

Windows program 1.0.1 shows the new warnings. 1.0.0 keeps working.

## 1.3.0 (2026-12-27)

What the Windows program needs, as small additions. The browser client works as before, and upgrading from 1.2.0 keeps all data (migration `0005` adds one table).

- `sudo uplinko-agent client-access`: address, certificate fingerprint and readiness check for the Windows program
- Text of PDF and Word documents is searchable, and readable with `GET /documents/{id}/text`
- `GET /sync`, `GET /interfaces`, `GET /backup-intelligence`, `POST /onboarding/propose` and `/onboarding/save`
- Optional request headers: `Idempotency-Key` stores a repeated request once, `X-Uplinko-Seen` refuses to overwrite a change that the user has not seen

The Windows program has its own versions and notes: `client/desktop/RELEASE_NOTES.md`.

## 1.2.0 (2026-12-27)

More protocols, service checks and a central schedule. Upgrading from 1.1.0 keeps all data and existing devices work as before.

**Protocols**
- SNMP v1; SNMPv3 with selectable algorithms; speed, discards, addresses, LLDP and CDP over SNMP; vendor profiles for MikroTik, Cisco, Huawei VRP and Huawei OLT
- SSH for MikroTik, Huawei VRP and Huawei OLT, in addition to Cisco
- Telnet for old Cisco and Huawei devices, after two approvals of an administrator
- Checks for ping, TCP, HTTP, HTTPS, TLS, DNS and NTP
- Certificates: discovery, chain, host name, protocols, weak ciphers, expiry alerts and renewal reminders
- Optional syslog receiver (`--syslog-port`)

**Monitoring**
- One central schedule with its own interval, timeout and retries for each device; no target is read twice at the same time
- Stored traffic, errors, discards, load, temperature and response times, with charts

**Changed**
- The application is English only. The language choice and the Urdu font are gone, the assistant always answers in English, and speech always becomes English text
- `WHISPER_DEFAULT_LANGUAGE` is no longer used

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
