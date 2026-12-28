# Uplinko Agent V50: gap report after version 1.3.1

> **For 1.5.0 see [STATUS.md](STATUS.md).** It adds personal memory, search by meaning, groups, planning and open questions.

> **Update, 28 December 2026, version 1.4.0.** The instruction workflow was built by direct order and is described in [ACCEPTANCE.md](ACCEPTANCE.md). It also closes these points of section 3: private notes, links between devices as records, the question about a port that is already used, recognising what an instruction wants, and alerts outside the page "Alerts". The tables below still show 1.3.1. **Decision 2 has changed: no Telegram or other outside service; alerts stay inside the program.**

Date: 27 December 2026. Source: server 1.3.1 and Windows client 1.0.1. The first edition of this report audited 1.3.0; this one records the correction of its four broken points. Phase 1 has not been started.

**GitHub, checked by cloning it on 27 December 2026:** `main` (`a3711a7`) carries the title "Server 1.3.0 and Windows client 1.0.0" and the tags `v1.3.0` and `client-v1.0.0`, but it contains the program of **1.2.0** plus two files in `Claude outputs`. Neither 1.3.0 nor the Windows client was ever uploaded, and there is no release. 1.3.1 is not on GitHub until it has been pushed and checked.

Specifications: Engineering Specification V50 and the V50 architecture correction (one server, many Windows clients).

## 1. Result

The base fits V50: one Ubuntu server, one PostgreSQL database, client separation in the API and in the database, a separate monitoring worker, encrypted credentials, read-only device access, and a Windows client without any engine of its own. **Nothing has to be rebuilt.**

What is missing is mainly the *personal agent*: private memory, conflict questions, semantic search, alert delivery outside the client, and approved changes.

| Status | In 1.3.0 | In 1.3.1 |
|---|---|---|
| Working | 28 | 31 |
| Partial | 27 | 30 |
| Broken | 4 | 0 |
| Missing | 31 | 29 |

### The four broken points

| # | Before (1.3.0) | Now (1.3.1) | Evidence |
|---|---|---|---|
| 1 | An SNMP community in a stored file reached the AI model and the search index | **Fixed.** Text is cleaned before the model, search, history and logs. Older data is cleaned by a separate command after a verified backup | 116 detection tests; `test_v131.py`; planted passwords on the installed server: 0 left in readable text of the database dump and in all logs (the uploaded files themselves are unchanged and still contain them) |
| 2 | Spoken passwords were stored and returned without a warning | **Fixed.** Removed from the transcript, warning shown, recording deleted | `test_spoken_secret_is_removed_warned_and_the_recording_is_not_kept`; speech was a mock |
| 3 | "I saved it" although nothing was stored | **Fixed.** The server saves, reads the note back and only then confirms. The model's own claims to have saved are removed | Save, read back, database down, refused write, missing row |
| 4 | 44 waiting questions: another user's page took 10.7 s | **Fixed.** AI runs in its own process, one question at a time, in turn between users, at most 3 waiting for each | Installed server, 44 questions: worst page 24 ms (idle 21 ms); a third user's question answered after 5.5 s |

### What stays true

- **Detection works with patterns.** A password that nothing announces ("use Falcon77 there") cannot be recognised, by this or any similar method. Upload configurations without secrets.
- **Uploaded files are stored unchanged**, only their searchable text is cleaned. The user is warned and must replace the file.
- **Older backups still contain the old passwords.** Cleaning does not make an exposed password safe again: change it on the device.
- A note keeps what its author types into it; search and AI see the cleaned text. Notes saved from the chat are visible to everyone in the network until personal memory exists (Phase 1), and the confirmation says so.
- There are no embeddings yet, so there was nothing to clean there.
- With the real Qwen3 model an answer may take much longer than the 2 seconds of the stand-in. Pages stay fast, but questions wait in the queue.

## 2. How this was checked

- `server/tests/audit_v50.py`: 15 audit runs that ask the present code to do what V50 demands and print what happens. Results are quoted as **P**. Repeated with 1.3.1.
- A load test with a slow stand-in for the AI model, on a complete installation (**L**).
- Automated tests (**T**), run with 1.3.1: 444 server (180 new), 12 Rust, 17 desktop, 21 web, 23 end-to-end. All passed.
- Upgrade of an installed 1.2.0 with data to 1.3.1: same rows, same files, backup restored and compared.
- Reading the source (**S**).

Devices, AI answers and speech were **simulated** everywhere. No real MikroTik, Cisco, Huawei or VSOL device, no real Qwen3 or Whisper model and no real Windows computer has been used. I have no access to your running server, so its data, backups and hardware are **not** audited; section 7 has the commands. "Installed server" always means my test installation.

## 3. Requirements

### Principles, architecture (V50 1, 2; correction 1, 2)

| Requirement | Status | Evidence |
|---|---|---|
| All AI, speech, storage, monitoring and device work on the server | Working | S: the client has no such module. T |
| The model proposes, the server decides | Working | S: 27 typed tools, all read-only, checked and audited |
| Facts only from records | Partial | P: an invented "Core-9 is connected to Switch 5 port 3" is shown, with a warning that nothing was looked up. V50 wants it refused |
| Untrusted content is data | Partial | S: the model has no tool that changes anything, so an instruction cannot act. No test with hostile files yet |
| Secrets never reach AI, logs, index, errors | Partial (was broken) | P, T: every recognised secret is removed; an unannounced one cannot be recognised |
| Read-only by default | Working | S, T: no code path writes to a device |
| TLS only, authenticated, rate limited | Working | T |
| Versioned API | Missing | P: paths are `/api/…` without a version |
| Separate queues for AI, extraction, monitoring, jobs, operations | Partial | S: monitoring, and now AI and speech, have their own processes. Documents are read in the API process |
| One slow client must not slow others | Working (was broken) | L, T: see section 1 |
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
| Secret detection before AI, log and index | Working (was broken) | P, T: before all three, with patterns |
| Recognise save, question, correction, reminder, operation | Partial | T: saving only |
| "Remember this" saves directly, with Undo | Partial (was broken) | T: saves and confirms truthfully; no Undo, the note can be deleted under Notes |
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
| Warning when a secret is typed or spoken | Working | P, T |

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
| Copy off the server, tested restore on a clean server | Missing | S: restore was tested on the same server only; every upgrade now restores the backup into a temporary database and compares it |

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
| 1.3.1 | The four broken points, no database migration | **done, waiting for your review** |
| Phase 1 | Personal scope, roles, sessions, two-step verification, `/api/v1` next to `/api`, capture pipeline with intent and Undo, records with versions, semantic search | A, B, I, K, L |
| Phase 2 | Links, VLAN assignments, address contexts, aliases, conflict questions | C, D |
| Phase 3 | Secure WireGuard upload, key rotation, host key alert, range discovery, job queues | E, F, J |
| Phase 4 | Delivery channel, root alerts, own-connection check, silence, download events | G, M |
| Phase 5 | Four backup facts, plans and approvals; execution only after test N | H, N |
| Phases 6, 7 | Chat first, notifications, approvals and updates in the client; restore on a clean server | O |

Existing tables are extended, not replaced. Existing records become organization records, so nobody loses access.

## 7. Your server

After the upgrade to 1.3.1. The first three commands change no stored data.

```bash
sudo uplinko-agent backup && sudo uplinko-agent verify-backup
sudo uplinko-agent redact-secrets
cat /opt/uplinko-agent/VERSION; lscpu | grep -E 'Model name|^CPU\(s\)'; free -h; df -h /var/lib; lspci | grep -iE 'vga|3d|nvidia'; sudo uplinko-agent status
# cleans the stored texts, after another verified backup:
sudo uplinko-agent redact-secrets --apply
```

`verify-backup` restores the backup into a temporary database and compares tables, rows and files. A restore on a clean server is test O in Phase 7. Until then, copy the backup **and** `/etc/uplinko-agent/backup.key` to two different places outside the server.

## 8. Decisions

| # | Decision | Status |
|---|---|---|
| 1 | Speech and AI tests | **Decided:** you provide recordings without real credentials. The model size follows from them and from the output of section 7 |
| 2 | Alert channel | **Decided:** Telegram, with minimal, non-sensitive content (Phase 4) |
| 3 | Devices and ranges approved for checks | Open: a written list for each client |
| 4 | Sources of download events | Open: leave out until a real source is named |
| 5 | Device changes | **Decided:** manual plans only (Phase 5) |
| 6 | Retention, and who sees user activity | Open; not needed before decision 4 |
| 7 | View a stored secret again | **Decided:** no viewing, only replace or revoke. **Not built yet:** 1.3.1 still allows viewing after entering the password again, because this approval covers the four corrections only. The originals saved by `redact-secrets --apply` are read this way, so finish that review before viewing is removed in Phase 3 |
