# Acceptance test of the agent, server 1.4.0 with Windows program 1.1.0

> The present state is in [STATUS.md](STATUS.md). This page is the record of 1.4.0.

Date: 28 December 2026. "Real" means the real component. **The routers are simulated** (they speak the RouterOS wire format), and no AI model was used for the eight steps. No real MikroTik, Cisco, Huawei or VSOL device and no person on a real Windows computer has been part of this test.

## 1. What 1.3.1 could do

| Step of the required workflow | 1.3.1 | 1.4.0 |
|---|---|---|
| Place for an instruction in the program | Missing without a network: the program showed only "Start here". With one, a chat that could not act | Works, first screen, also with nothing stored |
| 1 Understand and classify | Partial: questions and "Remember that" | Works by rules for the usual wording in English and some Roman Urdu; free text needs the AI model |
| 2, 3 Look at what is stored | Partial: a separate page | Works, first step of every task |
| 4 Name what is missing | Partial: a separate page | Works, for each device |
| 5 Collect from authorized sources | Worked, but only device by device, with a button | Works, from one instruction |
| 6 Organize without manual categories | Missing | Works: network, site, device, type, port, address, VLAN, connection, backup, tunnel |
| 7 Source, time, verification | Worked | Works, also for connections |
| 8 Say what is unknown | Partial: the model could state something it had not looked up | Works; an answer without a record is marked as general knowledge |
| 9 Use it later | Partial | Works |
| 10 No copies, history | Partial: a second entry was refused or duplicated | Works; conflicts are asked about |
| Alerts in the program | Partial: only on the page "Alerts" of the selected network | Works on every page for all networks |

## 2. The eight steps

Run with `E2E_TEST=test_acceptance.py client/desktop/e2e/run.sh`: the real program against the real server with TLS, PostgreSQL and the monitoring service, beginning with an empty installation. All passed.

| # | Step | Result | Evidence |
|---|---|---|---|
| 1 | One instruction to collect a network | passed | [picture](acceptance/2-collected.png) |
| 2 | Existing records are checked | "3 devices, 9 interfaces, 3 addresses, 2 connections" | API answer in [evidence.txt](acceptance/evidence.txt) |
| 3 | Missing information is identified | "OLT-Gujrat: access method and login; never read" | same |
| 4 | Collected from authorized sources, reading commands only | 3 of 3 devices | same |
| 5 | Saved with source, time, verification | 4 devices, 9 interfaces, 3 addresses, 3 connections; logins encrypted | database tables in the same file |
| 6 | Program closed and opened: everything is there | passed | test 6 |
| 7 | Follow-up questions | connection, "its" address, traffic, missing information | [picture](acceptance/3-follow-up.png) |
| 8 | Nothing invented | "Core-R9 is not stored in Core Network. I do not guess." | same file |
| + | A router stops: alert in the program, on another page, with the backup | passed | [picture](acceptance/5-alert.png) |

The same workflow also passed on a complete installation (Docker, nginx, separate processes, HTTPS port) that was upgraded from the 1.3.1 on GitHub with data in it: backup restored and compared before the change, old records still there, no password in the database dump or in any log.

## 3. Still partial or missing

- Real devices, Qwen3 with your texts, Whisper with your recordings, and the window on a real Windows have not been tested.
- **Free text** beyond the usual wording needs the AI model (`sudo uplinko-agent models`). Without it, the text is kept as a note and can be searched. Instructions in Urdu or Hindi script are not understood by rules.
- **VSOL OLTs** are read with SNMP only, and only standard values. ONTs are not stored as devices.
- **WireGuard**: details are stored and the keys encrypted. A tunnel is watched only if it ends on this server; the agent does not set one up by itself.
- **Network groups** inside one network do not exist as records; sites and device types do the grouping.
- **Pictures and scans** are not read. **Reminders** and **deleting** are done on their pages, not in the chat.
- A device has one access method. A second login is kept under Secrets.
- The task bar button blinks for a new alert; there is no Windows pop-up. With the program closed, alerts wait on the server.
