# Architecture

```text
Administrator and clients, one address and one port

Browser ──HTTPS──> web (nginx, React) ──> api (FastAPI) ──> db (PostgreSQL, row-level security)
                                            │  └──> ollama (qwen3:8b), not reachable from outside
                                            └── Faster-Whisper (in the api container)
worker (monitoring) ──> db
       └── read-only: RouterOS API, SSH show commands, SNMP, ping ──> devices, over the host's routes and WireGuard
web page ──> request file in /var/lib/uplinko-agent/control ──> host service (backup or restore only)
host timer: wg show all dump ──(secret columns removed)──> /run/uplinko-wg/status.json ──> worker
```

| Folder in `server/app` | Role |
|---|---|
| `transmission/drafts.py` | One draft shape that voice, Excel and the form all produce |
| `transmission/service.py` | Validation, name matching, saving, verification against device data |
| `transmission/excel.py` | Template, preview, all-or-nothing import |
| `topology/engine.py` | Builds diagrams from `path_relationships` and neighbour data |
| `connectors/` | Read-only device access; the only code that talks to devices |
| `discovery/collector.py` | Authorized-network gate, storing what a device reported |
| `monitoring/correlate.py` | Status rules as pure functions |
| `monitoring/scheduler.py` | Central schedule with leases, one row for each device and check |
| `monitoring/worker.py` | Runs what is due, then evaluates paths and alerts; checks the backup when a primary fails |
| `monitoring/measure.py` | Traffic rates from counters, stored measurements |
| `connectors/` | One module for each protocol; `connectors/snmp/profile_files` holds the vendor profiles |
| `checks/` | Ping, TCP, HTTP, TLS, DNS and NTP checks, certificates and renewal reminders |
| `syslog/` | Optional log receiver, its own container |
| `monitoring/recorder.py` | Checks, events and status history |
| `alerts/engine.py` | Alert lifecycle; a unique index prevents duplicates |
| `ai_engine/tools.py` | The 27 functions the model may call |
| `ai_engine/extract.py` | Speech or text to draft, with a check that numbers were really said |
| `wireguard/status.py` | Key validation, overlap check, handshake rules |
| `api/tenants.py` | Client accounts, for the administrator only |
| `api/workspace.py` | Notes, documents, secrets, incidents, reminders, saved chats |
| `services/reminders.py` | Reminder schedule, run by the worker |
| `core/redact.py` | Removes keys and passwords from text before it is stored or sent to the model |

## Accounts and isolation

```text
tenants (client account) ── users (sign-ins, role "client")
   └── groups (networks) ── every other record: tenant_id + group_id
clients = customers or branches inside a network, not the client account
```

A network without an account belongs to your own team. The database trigger `set_tenant_from_group` writes `tenant_id`; the row-level security policy needs both the network and the account to match the signed-in user. `tests/test_tenants.py` calls every API route as one client with the ids of another.

## Decisions

- **The model never decides facts.** It chooses tools and words the answer. Records, diagrams and statuses come from deterministic code. An extracted VLAN that does not occur in the transcript is blocked.
- **Isolation twice.** The API checks group membership, and PostgreSQL filters every table by the account and networks of the signed-in user, even for a query that forgot to.
- **Own RouterOS client.** The protocol is small, the usual library is GPL, and this way only an allow-list of read commands can be sent.
- **NetBox and LibreNMS** are not bundled. The data model follows NetBox's ideas (sites, devices, interfaces, VLANs, prefixes, tenancy). LibreNMS can be connected and is optional.

- **No task queue product.** The schedule is a table in PostgreSQL with leases. That is enough for this load, allows more than one worker, and leaves fewer parts to operate. Everything it learns is stored in PostgreSQL.
- **Monitoring does not need the AI.** The worker never calls Ollama or the speech engine.

## Data that is kept

Audio is deleted after transcription unless `AUDIO_RETENTION_DAYS` is set. Monitoring events are kept for `EVENT_RETENTION_DAYS`. The change history is append-only for the application.

## Development

```bash
cd server && python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest ruff
# Tests need PostgreSQL with roles uplinko_owner/o and uplinko_app/a and a database uplinko_test owned by uplinko_owner.
.venv/bin/pytest
cd ../client/web && npm ci && npm test && npm run dev
```

A new group-owned table needs a migration that also enables row-level security, as in `migrations/versions/0004_protocols_and_scheduler.py`.
