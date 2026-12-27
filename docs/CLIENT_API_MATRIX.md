# API integration matrix of the Windows program

All paths start with `/api`. **Sign-in**: cookie `uplinko_session` and header `X-Requested-With: uplinko`. `group_id` selects a network; the server checks it against the account. Permissions are the server's own. Request and response formats: [openapi.json](openapi.json).

## Used as they were in 1.2.0

| Function | Endpoint | Permission | Request, response | Client part |
|---|---|---|---|---|
| Server state | `GET /health` | none | `status`, `version` | `core/net.rs` |
| Sign-in, sign-out, password | `POST /auth/login`, `/auth/logout`, `/auth/password` | own account | username, password; user with permissions | `SignIn.tsx`, `core/net.rs` keeps the cookie |
| Session restoration | `GET /auth/me` | session | user | `App.tsx` |
| Networks | `GET, POST, PUT, DELETE /groups` | read; `groups.manage` | name, requested addresses | shared page |
| Own account | `GET, PUT /workspace`, `GET /workspace/activity` | read; `records.write` | profile | shared page |
| Sites, organizations, LANs, services | `/locations`, `/organizations`, `/lans`, `/services` | read; `records.write` | record | shared pages |
| VLANs | `GET, POST /vlans`, `DELETE /vlans/{vid}` | read; `records.write` | number, name | shared page |
| Customers and paths | `/clients`, `/clients/{id}/transmission`, `/transmissions`, `/transmissions/validate`, `/transmissions/{id}/history` | read; `records.write` | draft with primary and backup | shared pages |
| Devices | `/devices`, `/devices/{id}`, `…/collect`, `…/credential`, `…/interfaces`, `…/history` | read; `records.write` | device; the credential is write-only | shared pages |
| WireGuard | `/wireguard/sites`, `/wireguard/peers` | read; `records.write` | public values only | shared page |
| Topology | `GET /topology` | read | nodes, links, evidence | `Map.tsx` |
| Spreadsheets | `/imports`, `/imports/inspect`, `/imports/{id}/commit`, `/imports/template` | `records.write` | file, column mapping | shared page |
| Speech | `POST /voice/transcribe` | `assistant.use` | recording; English text | `Onboarding.tsx`, shared page |
| One path from text | `POST /voice/extract` | `assistant.use` | text; draft with questions | `Onboarding.tsx`, shared page |
| Questions, chats | `POST /assistant/ask`, `/conversations` | `assistant.use` | question; answer with lookups | shared page |
| Monitoring | `/monitoring/overview`, `/monitoring/checks`, `/monitoring/events`, `/checks`, `/certificates`, `/schedule`, `/syslog` | read | state, evidence, times | `Dashboard.tsx`, shared pages |
| Alerts | `/alerts`, `/alerts/{id}/acknowledge` | read; `alerts.ack` | alert | shared page |
| Incidents, reminders, notes | `/incidents`, `/reminders`, `/notes`, `/information` | read; `records.write` | record | shared pages |
| Documents | `/documents`, `/documents/{id}/download` | read; `records.write` | file up to 10 MB | `Documents.tsx`, `uploads.ts` |
| Secrets | `/secrets`, `/secrets/{id}/view` | `secrets.use` | shown only after the password | shared page |
| Server services | `GET /system/status` | read | AI and speech model | `Settings.tsx` |

## Missing in 1.2.0, added in 1.3.0

| Missing | Addition | Permission | Client part |
|---|---|---|---|
| Learn what changed without loading everything | `GET /sync?group_id&since&events_since`: position in the change history, changes, events. Built on the existing history | read | `sync.ts` |
| Repeat an upload or a creation safely | Header `Idempotency-Key` on `POST`. Table `request_keys`, kept for 24 hours, readable only by the server itself | as the endpoint | `bridge.ts`, `core/once.py` |
| Same file under another name | Form field `refuse_duplicate` on `POST /documents` | `records.write` | `uploads.ts` |
| Notice that someone else changed the record | Header `X-Uplinko-Seen` on changes: `409` with who, when and what | as the endpoint | `bridge.ts`, `Conflict.tsx` |
| Text of PDF and Word files | `GET /documents/{id}/text`; read in a separate process with limits | read | `Onboarding.tsx` |
| Sites, devices, LANs and services from a text or configuration | `POST /onboarding/propose`: stores nothing | `assistant.use` | `Onboarding.tsx` |
| Store a reviewed proposal together | `POST /onboarding/save`: all or nothing; devices without access and monitoring | `records.write` | `Onboarding.tsx` |
| All interfaces of a network | `GET /interfaces` | read | `Interfaces.tsx` |
| Backup categories, alternatives, affected customers, checks | `GET /backup-intelligence` | read | `Backups.tsx` |

Not possible with this API, and so not in the program: extending a session without a new sign-in, working on records without a connection, reading pictures.
