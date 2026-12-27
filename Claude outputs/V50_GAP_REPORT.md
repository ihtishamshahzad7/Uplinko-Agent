# Uplinko Agent V50: Phase 0 audit and gap report

Date: 27 December 2026. Audited source: server 1.3.0 and Windows client 1.0.0. On GitHub `main` is still 1.2.0; 1.3.0 has not been pushed yet.
Specifications: Engineering Specification V50 and the V50 architecture correction (one server, many Windows clients).

## 1. Result

The base fits V50: one Ubuntu server, one PostgreSQL database, client separation in the API and in the database, a separate monitoring worker, encrypted credentials, read-only device access, and a Windows client without any engine of its own. **Nothing has to be rebuilt.**

What is missing is mainly the *personal agent*: private memory, saving from chat, conflict questions, semantic search, alert delivery outside the client, and approved changes.

| Status | Requirements |
|---|---|
| Working | 28 |
| Partial | 27 |
| Broken | 4 |
| Missing | 31 |

**The four broken points should be fixed first**, before real device configurations are uploaded:

1. **Secrets can reach the AI prompt and the search index.** A stored text file with `snmp-server community X RO` sent X to the AI model. Its complete text, passwords included, is in the search index. The AI model runs on your own server, so nothing left the machine, but V50 forbids it, and the present `SECURITY.md` claimed more than the code does.
2. **Spoken passwords are stored** in the transcript and are returned without a warning.
3. **A false "I saved it".** The assistant has no function that saves. If the model says that it saved something, the user sees that sentence although nothing was stored.
4. **Many waiting AI questions block the API for everyone.** With 44 questions waiting, another user's page took 10.7 seconds instead of 0.02. With 20 there was no effect. Monitoring is a separate process and was not part of this test.

## 2. How this was checked

- `server/tests/audit_v50.py`: 15 audit runs that ask the present code to do what V50 demands and print what happens. Results are quoted as **P**.
- A load test with a slow AI model (**L**).
- The existing automated tests: 264 for the server, 12 Rust, 17 desktop, 21 web, 23 end-to-end (**T**). They passed today and were not run again for this report.
- Reading the source (**S**).

Devices, AI answers and speech were **simulated** everywhere. No real MikroTik, Cisco, Huawei or VSOL device, no real Qwen3 or Whisper model and no real Windows computer has been used. I have no access to your running server, so its data, backups and hardware are **not** audited; section 7 has the commands.

## 3. Requirements

### Principles, architecture (V50 1, 2; correction 1, 2)

| Requirement | Status | Evidence |
|---|---|---|
| All AI, speech, storage, monitoring and device work on the server | Working | S: the client has no such module. T |
| The model proposes, the server decides | Working | S: 27 typed tools, all read-only, checked and audited |
| Facts only from records | Partial | P: an invented "Core-9 is connected to Switch 5 port 3" is shown, with a warning that nothing was looked up. V50 wants it refused |
| Untrusted content is data | Partial | S: the model has no tool that changes anything, so an instruction cannot act. No test with hostile files yet |
| Secrets never reach AI, logs, index, errors | **Broken** | P: see section 1 |
| Read-only by default | Working | S, T: no code path writes to a device |
| TLS only, authenticated, rate limited | Working | T |
| Versioned API | Missing | P: paths are `/api/…` without a version |
| Separate queues for AI, extraction, monitoring, jobs, operations | Partial | S: monitoring has its own process. AI, speech and documents run inside the API process |
| One slow client must not slow others | **Broken** | L: see section 1 |
| Semantic index | Missing | P: the database has no vector extension |
| Encrypted file storage | Partial | S: files are in the database; backups are encrypted, the stored files are not |
| Client says clearly when the server is away, queues no operation | Working | T: only document uploads wait, in memory |

### Memory (V50 3)

| Requirement | Status | Evidence |
|---|---|---|
| Personal scope | Missing | P: a colleague of the same organization and the server administrator both read a private note |
| Organization, group and site scope | Working | T |
| Explicit sharing | Missing | S |
| Categories that users can add | Partial | S: own fields and tags exist, categories do not |
| Full record header (scope, validity, confidence, version …) | Partial | S: owner, source, reference, times and verification exist; scope, valid-from and valid-to, confidence and version do not |
| Six verification states | Partial | S: three exist (learned, unverified, verified) |
| Search, correct, delete, history | Working | T |
| Export | Missing | S: spreadsheet import only |

### Capture (V50 4)

| Requirement | Status | Evidence |
|---|---|---|
| One pipeline for all inputs | Partial | S: voice, text, documents, spreadsheets and configurations each have their own way |
| Original stored with hash | Partial | S: documents yes; recordings are deleted after transcription |
| Text from PDF, DOCX, TXT, CSV, XLSX, configurations | Working | T |
| Text from images and diagrams | Missing | S |
| Secret detection before AI, log and index | **Broken** | P: known patterns only, and not before the index |
| Recognise save, question, correction, reminder, operation | Missing | S |
| "Remember this" saves directly, with Undo | **Broken** | P: see section 1 |
| Confirmation for network records and documents | Working | T: nothing is stored before review |
| Ask when device or port is ambiguous | Partial | T: "Which device is SW-9?" is asked. P: "SW-38" does not find "Switch 38" |
| Aliases | Missing | P |
| GE1 and SFP+ 1 kept apart | Working | P |
| Port names per vendor, original wording kept | Partial | P: "GE1" is not matched with "GigabitEthernet1" |
| Conflict on a used port: ask, supersede, keep the old version | Missing | P: a second destination for GE1 was accepted without a question, and both links are drawn. The old value is only in the change history |
| Repeated request creates no duplicate | Working | T, for the Windows client |
| English, Urdu, Pashto, Roman Urdu measured | Missing | S: speech always becomes English text; accuracy was never measured |

### Answers (V50 5)

| Requirement | Status | Evidence |
|---|---|---|
| Permission filter before search | Working | T: also enforced by the database |
| Exact matching for IP, VLAN, port | Partial | S: VLAN and port have exact tools; an IP is only found by text search |
| Keyword search | Working | T |
| Semantic search | Missing | P |
| Source, date and verification in the answer | Partial | S: the tools return them, the model may leave them out |
| Several matches: ask | Working | S |
| General knowledge marked as such | Missing | S |
| Follow-up questions use the conversation | Working | S: up to the last six messages |

### Reminders and documents (V50 6)

| Requirement | Status | Evidence |
|---|---|---|
| Recurrence, runs without a client | Working | T |
| Time zone Asia/Karachi, delivery status | Missing | P: a time without a zone is refused; there is no zone or delivery field |
| Missed reminder: once, marked late | Partial | P: delivered once, not marked late |
| Page or cell reference | Partial | S: spreadsheets have sheet and row, documents have none |
| Failed extraction reported | Working | T |
| Deleted document flags its facts | Missing | P: the device from the deleted file stays without a mark |

### Network (V50 7, 9)

| Requirement | Status | Evidence |
|---|---|---|
| Organizations, sites, devices, interfaces, VLANs, WireGuard, services | Working | T |
| Link between two interfaces as an own record | Missing | S: a link exists only inside a customer's path. "OLT GE1 connects to Switch 38" needs a customer |
| Path as an ordered list of links | Partial | S: ordered list of devices with ports |
| VLAN assignment, tagged or untagged | Missing | P |
| Overlapping private ranges per site | Partial | P: separate between clients and networks, refused for two sites of one network |
| Backup: activation, dependencies, last test | Missing | S |
| ICMP, DNS, TCP, SNMP, SSH read-only, WireGuard, traffic, TLS, syslog, LLDP/CDP | Partial | T with **simulated** devices; not verified on real hardware |
| Only approved targets, checked again when the job runs, names resolved | Working | T |
| Fixed SSH commands | Working | T |
| Discovery inside approved ranges | Partial | S: neighbours of known devices; no search through a range |

### Secrets (V50 8)

| Requirement | Status | Evidence |
|---|---|---|
| Separate encrypted store, key outside the database | Working | S, T |
| WireGuard keys to the vault, only public data kept | Partial | T: the client throws the keys away. V50 wants the server to read the file and keep the keys in the vault |
| Key rotation and revocation | Missing | S |
| API never returns a stored secret | Partial | S: a user can view an own secret after entering the password again. **Decision 7** |
| Changed SSH host key stops and alerts | Partial | S: the login stops; the alert is only a minor "cannot be read" |
| Warning when a secret is typed or spoken | Missing | P |

### Monitoring and alerts (V50 10)

| Requirement | Status | Evidence |
|---|---|---|
| 60 seconds, down after 3 failures, second signal | Working | P |
| Recovered after 2 successes | Missing | P: one success is enough |
| Unreachable and Maintenance states | Missing | S |
| One root alert for an upstream failure | Missing | P: one outage gave six alerts |
| Server detects its own lost connection | Missing | P: same test |
| No duplicates, acknowledge, automatic recovery | Working | T |
| Silence, escalate | Missing | S |
| Delivery with the client closed | Missing | P: no channel. The client itself shows no Windows notification either |

### Events, changes (V50 11, 12)

| Requirement | Status | Evidence |
|---|---|---|
| Download events | Missing | P: only syslog messages are stored |
| Configured, present, healthy and last tested as four facts | Partial | T: category, status and evidence; no "last tested" |
| Plan, approval, execution, rollback | Missing | P: this is intended so far, because the product was read-only |

### Jobs, security, backup (V50 13, 14; correction 5)

| Requirement | Status | Evidence |
|---|---|---|
| Schedule with lock, retry, last and next run, recovery | Working | T |
| Watchdog outside the worker | Partial | S: the page shows a stopped worker and Docker restarts a dead process; nobody is notified |
| Isolation in API and database, role cannot bypass it | Working | P: no superuser, no bypass, the audit log cannot be changed |
| Roles Owner, Admin, Operator, Viewer, Delegate for client accounts | Missing | P: every client sign-in has the same role |
| Two-step verification | Missing | P |
| Session revocation | Partial | P: blocking a sign-in ends all its sessions. There is no list of sessions, so a single lost laptop cannot be cut off |
| Uploads: type, size, scan, isolated parsing | Partial | S: PDF and Word are parsed in a separate process; Excel and audio are not; no virus scan |
| Daily encrypted backup of data, files and vault | Working | T |
| Copy off the server, tested restore on a clean server | Missing | S: restore was tested on the same server only |

### Windows client (correction 2)

| Requirement | Status | Evidence |
|---|---|---|
| Login, server address, certificate check, several installations | Working | T on Linux; not on real Windows |
| Two accounts at the same time, no mixing, one logout leaves the other | Working | P, over the API |
| Chat as the main screen | Partial | S: the program starts with a dashboard |
| Notifications, approvals, update mechanism | Missing | S |

## 4. Acceptance tests today

| Would pass with simulated parts | Would pass in part | Would fail |
|---|---|---|
| I isolation, J recovery | B documents (no page reference), E secrets, F discovery, H backup, L honesty | A personal memory, C network memory, D VLAN, G download event, K conflict, M alerts, N changes, O clean restore |

Of the 12 multi-client tests, 4, 7, 8, 9, 10 and 12 have automated evidence, partly over the API. Test 5 and 6 need personal memory. Test 11 needs a session list. Tests 1 to 3 need two real Windows computers, which only you can provide.

## 5. Unclear or not possible as written

1. **Private from the administrator.** The program can hide personal memory from every administrator page and API. Someone with root access to the server can still read the database. Encryption with each user's own password would prevent that, but would also end search and reminders. *Proposal:* enforce it in the program and in PostgreSQL, record every exception, and say this openly to users.
2. **Pashto and mixed speech.** The present small Whisper model must be expected to be weak in Pashto. *Proposal:* measure with your recordings first, and keep typing as the safe way.
3. **Show the transcript.** Today speech is turned directly into English. V50 needs the original words too. *Proposal:* store both, keep the interface English.
4. **"Physically present".** Only LLDP, CDP, MNDP or a live port can show this. Without them the honest value is "not known".
5. **Download events.** Flow data cannot prove a download, and file names in encrypted traffic are invisible. It is also personal data: ask a lawyer about your duties before collecting it.
6. **Device changes.** MikroTik has a safe mode, and some Cisco and Huawei systems have a timed rollback. For VSOL and many OLTs I know of none. *Proposal:* manual plans there.
7. **No invented facts, 95 % correct.** This can be measured, not guaranteed. The 100 questions must be real ones from you.
8. **Simple client without unnecessary dashboards** conflicts with the 12 sections of the earlier client specification. *Proposal:* the chat becomes the first screen, the other sections stay in the menu.

## 6. Proposed order

| Step | Content | Tests |
|---|---|---|
| 1.3.1 | The four broken points. No migration that changes data | new tests for each |
| Phase 1 | Personal scope, roles, sessions, two-step verification, `/api/v1` next to `/api`, AI queue, capture pipeline with intent and Undo, records with versions, semantic search | A, B, I, K, L |
| Phase 2 | Links, VLAN assignments, address contexts, aliases, conflict questions | C, D |
| Phase 3 | Secure WireGuard upload, key rotation, host key alert, range discovery, job queues | E, F, J |
| Phase 4 | Delivery channel, root alerts, own-connection check, silence, download events | G, M |
| Phase 5 | Four backup facts, plans and approvals; execution only after test N | H, N |
| Phases 6, 7 | Chat first, notifications, approvals and updates in the client; restore on a clean server | O |

Existing tables are extended, not replaced. Existing records become organization records, so nobody loses access.

## 7. Before any migration: your server

Run this on the server. It makes a backup, checks that it can be decrypted and read, and collects the facts for the decisions. It changes no data and prints no secrets.

```bash
sudo uplinko-agent backup
f=$(sudo sh -c 'ls -t /var/backups/uplinko-agent/*.gpg | head -1')
sudo gpg --batch --quiet --pinentry-mode loopback --passphrase-file /etc/uplinko-agent/backup.key -d "$f" | tar -tvf - && echo "BACKUP READABLE: $f"
cat /opt/uplinko-agent/VERSION; lscpu | grep -E 'Model name|^CPU\(s\)'; free -h; df -h /var/lib; lspci | grep -iE 'vga|3d|nvidia' ; sudo uplinko-agent status
```

This proves that the backup is readable. A restore on a clean server is test O in Phase 7; until then, copy the backup **and** `/etc/uplinko-agent/backup.key` to two different places outside the server.

## 8. Decisions

| # | Decision | Recommendation |
|---|---|---|
| 1 | AI and speech local or external | Local. Decide on the model size after the output of section 7 and a test with 20 to 30 of your recordings in Urdu, Pashto and mixed speech |
| 2 | Alert channel | Telegram: free, no approval by a third party, works with a closed client. The server then needs outgoing access to Telegram, and alert texts pass through their servers. E-mail is the alternative if that is not acceptable |
| 3 | Devices and ranges approved for checks | A written list for each client |
| 4 | Sources of download events | Leave out until a real source is named |
| 5 | Device changes in the first release | Manual plans only |
| 6 | Retention, and who sees user activity | 90 days; only the organization's owner. Not needed before decision 4 |
| 7 | May a user view an own stored secret again? | No, as V50 says: replace or revoke only. This removes a function that exists today |
