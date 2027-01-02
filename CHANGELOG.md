# Release notes

## 1.8.1 (2027-01-03)

Server only; the Windows client stays at 1.5.0. No migration.

- **The installer, `status`, `test-ai` and `benchmark --choose` say when the processor of the server lacks AVX2 and FMA**, and where to switch them on in Proxmox and VMware. Without them a model reads about 9 times and writes about 4 times more slowly (measured)
- In a conversation the model reads only what is new: facts stand before the conversation, the clock is given only when it is asked for, and the beginning of a long conversation no longer moves with every message
- The first loading of the models is not given up after 120 seconds and begun again
- A large model of an earlier version is taken out of the memory at the start
- Corrected: "Collect my network information" went to another network if that one had the name "My network". It now means the open one

## 1.8.0 (2027-01-02)

**Conversation is no longer a job.** Migration 0010 adds the table `agent_messages` and one column; nothing that is stored is changed, and earlier conversation is still shown. Contains everything of 1.7.0, which was not published.

- **A path of its own** (`POST /api/agent/messages`): greetings, introductions, replies and questions about records are answered at once by threads that do nothing else. No row is made in the task table. A task is created only for real work, and the message points to it
- **Order and context**: what one person writes is answered in the order in which it was written, each answer knows the ones before. Different people do not wait for each other
- **A long collection holds up nothing**: a greeting is answered beside it, and other work of the same person runs beside it (up to three tasks; changes still one after the other)
- **Facts are neither saved silently nor lost.** "Remember that ..." stores. A fact that is only mentioned is confirmed in your own words with the question "Shall I remember that?"; until you answer, the Agent knows it in the conversation and says that it is not saved
- "What do you know about my organization?" is answered from what you told and what is stored
- **Each model has processors of its own.** When both used all of them, a greeting took up to 19 seconds while the other model planned; now 1 to 2
- The same message or instruction sent twice while the first is open is one. Stop works for waiting and for running messages and tasks
- **Waiting and thinking are measured apart** for every message: in the log, in the answer, and for administrators at `/api/agent/speed`
- "please arrange ..." is always work, whatever a small model thinks of it. "yes" to a friendly question can not confirm an earlier deletion

## 1.7.0 (2027-01-02)

**The Agent answers in seconds.** No database migration; `sudo uplinko-agent rollback` goes back. The upgrade changes the AI settings of the server once and prints each change.

- **Corrected: the AI ran from the disk.** The installer gave the AI service half of the memory. On a server with 11 GB that was 5 GB, while qwen3:8b with its context needs almost 7, so the rest was read from swap for every word. Memory, processors and threads are now fitted to the server, swap is not used for models any more, and a model that does not fit says so
- **Two small models instead of one large**: `qwen3:1.7b` talks and sorts messages, `qwen3:4b-instruct` plans and answers questions. Each stands in for the other. Both stay loaded and have read their instructions before the first message
- **Three ways**: conversation goes to the fast model and plans nothing; questions about records are looked up first and explained in one request; work is planned, carried out and read back. Free words are sorted by the model, not by a list of words; if the model and the words disagree, the strong model decides, so nothing is lost
- **Answers appear while they are written**, and Stop ends the model at once
- Prompts begin with what never changes, so a model reads that only once. The planner gets the names that fit the message, not all of them
- Conversation has a line of its own and does not wait behind a long plan
- An answer about your own records that the model gave without looking anything up is not shown any more
- New: `sudo uplinko-agent test-ai` (the eight acceptance tests with the real model, database, a restart and several people at once), `benchmark --choose` (compares models on this server and uses the best), `tune`
- After an update with the button, the new models load in the background; until then the old one answers

## 1.6.0 (2027-01-02)

**Sign-in and stored secrets are safer.** Migration `0009` adds some columns. Nothing changes for anybody until two-factor sign-in is turned on.

- **Two-factor sign-in** with an authenticator app, for staff and client accounts, with ten recovery codes. Each code works once; guessing is stopped after ten tries. An administrator can require it for administrators or for everybody
- Lost phone: an administrator resets it with the own password; for the last administrator: `sudo uplinko-agent reset-two-factor USERNAME`
- **Where you are signed in**: program, address, last use; end one session or all others
- **Stored secrets can no longer be viewed**, by nobody: only replaced or deleted. This was decided for 1.3.1 and is done now
- Update the Windows programs to 1.3.0 **before** turning two-factor on; older ones cannot ask for the code

## 1.5.1 (2026-12-28)

**Corrected: the agent answered "hi" with a fixed text.** Greetings were caught by a rule that showed the same instructions each time, and the AI model was never asked. Migration `0008` lets a conversation exist without a network.

- Conversation is written by the configured AI model, with your name, your preferences, the time, the state of the open network and the last messages. No fixed text is shown in its place
- Talk, questions and work are separate. Talk creates nothing and is not called "Completed"; only confirmed work is
- Free wording goes to the model, which first decides: conversation, question, information or work. Clear instructions are still carried out by exact rules and confirmed by the database
- **If the AI model fails, the real reason is shown**: not running, not installed, too slow, empty answer, and what to do
- "What did I tell you yesterday?" answers from your own messages and notes; also today, last week, on Friday
- Every request to a model is recorded with its task: model, time, tokens or error
- What a model adds of its own to a record is left out

## 1.5.0 (2026-12-28)

**The agent acts, asks and explains.** Upgrading keeps all data; migration `0007` adds two tables and some columns, and `sudo uplinko-agent rollback` goes back. Details and what is still missing: [docs/STATUS.md](docs/STATUS.md).

- **Corrected: voice.** In all earlier versions every recording was refused, because two libraries did not fit together. WAV, MP3, M4A, OGG and WebM are read now, and each problem has its own message
- **Corrected: a request is never kept as a note.** What is not understood is asked about
- Groups of devices with code, description, location, organization and parent group; sites and organizations; putting devices into them
- Several instructions in one message become one plan with steps. A question that is open is answered by the next message or a click, also after a restart. A running task can be stopped
- "that site", "the new switch", "them" are understood from the last instructions; if more than one fits, the agent asks
- Personal, organizational and network memory. Preferences belong to one person and are used in later answers. Reminders and deleting (after a yes) in the chat
- "Why is … down?", "What is wrong with my network?": cause, evidence, how sure, next checks
- The AI model plans free wording, also in Urdu script. The server carries out only values that you wrote or that are stored
- Several AI models in order, with test and fallback; search by meaning with a local model; `sudo uplinko-agent benchmark`
- **Update button**: the Windows program (1.2.0) updates itself, and administrators update the server from it

## 1.4.0 (2026-12-28)

**The agent.** One place for instructions, information to store and questions, in the Windows program (1.1.0) and in the browser. Upgrading keeps all data; migration `0006` adds two tables and one column.

- One instruction is carried out completely on the server: understand, compare with the stored records, store, find what is missing, read the devices that may be read, organize, report. It is a stored task with progress and result; it survives a restart of the client and of the server
- Networks, devices, sites, connections and VLANs are created from your words. A second mention completes a record instead of making a copy; corrections keep the old value in the history
- Logins, SNMP communities and WireGuard files in an instruction are encrypted before the text is stored or read by anything else, and go to the device or to Secrets
- Connections between devices are records now: reported by LLDP, CDP or MNDP, or told by you. Neighbours that nobody entered are found and stored without access
- Answers come from the records, with source and age. What is not stored is not guessed. The common instructions and questions work without the AI model; the model only helps with free text
- A recorded backup is named in the alert: "Core-R1 does not answer. Backup: Core-R2, HEALTHY"
- New alerts appear in the Windows program on every page. Nothing is sent to an outside service
- Notes from the agent are private unless you say "for everyone"; the database enforces it, also for administrators of the program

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
