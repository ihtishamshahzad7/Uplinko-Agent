# Uplinko Agent Client for Windows

A Windows program for the clients of an Uplinko Agent server. It contains no database, no AI model and no monitoring. It talks to the server only, over HTTPS, with the same accounts and permissions as the browser client.

## Install from GitHub

1. On the server (once): upgrade to 1.3.1 or newer, then run `sudo uplinko-agent client-access`. It checks the server and prints the address and the fingerprint of the certificate. Add `--allow-from 192.0.2.0/24` to open the port for one network in UFW. The command changes nothing else and can be repeated.
2. On the Windows computer: open the **Releases** page of the repository, take the newest *Uplinko Agent Client* and download `UplinkoAgentClient-…-x64-setup.exe`.
3. Open it. It installs for the current Windows user, without administrator rights, with a Start Menu entry and, if you want, a desktop shortcut. If WebView2 is missing (rare on Windows 10 and 11), Microsoft's own installer adds it.
4. Start the program, enter the address, press **Test connection**, compare the fingerprint and sign in.

Unattended: `UplinkoAgentClient-…-x64-setup.exe /S`

**Update**: from 1.2.0 on with one click under **Settings, Program version**, or with the notice at the top of a page. Before that, open the newer installer once. An older version cannot be installed over a newer one. **Uninstall**: Windows Settings, Apps. This also removes the session from the Windows Credential Manager. Data on the server is not touched.

## First use

| Section | What it is for |
|---|---|
| Dashboard | State of the network, alerts, backup coverage, missing information. A value that the server cannot give is shown as not available |
| Network sites | Sites, customers and their paths, LANs, VLANs, services. **Add information** reads a description, a PDF, Word or text file, or a MikroTik, Cisco or Huawei configuration into proposed records |
| Devices, Interfaces, WireGuard | Inventory, with what the devices reported and when. A WireGuard file is read on your computer and its keys are dropped |
| Topology | Zoom, search, filter by site, and correct a wrong link in the path it comes from |
| Backup intelligence | For each customer: primary and backup in full, how sure the backup is, who else is affected, what to check |
| AI assistant | Questions about recorded data, saved chats, teaching by voice, text and files |
| Monitoring, Alerts, Documents | As on the server, with the time of each reading |
| Settings | Server, session, synchronisation, versions |

**Where a proposed record comes from**: *Verified* means that the server read it from the device. *You provided it* means that it is written in your text or file. *Inferred* means that the AI concluded it; such lines are not selected until you do it. *Assumed* names single values that are not in the text. Nothing is stored before you press save, and saving never makes the server contact a device: an administrator approves addresses, and access is turned on for each device.

**Backup results**: *Verified available* needs a complete record, confirmation by the devices and a healthy last check. *Configured but unverified* is a recorded backup without that proof. *Suggested alternative* is a chain of known links that nobody has checked for this customer. *No known backup path* also covers a recorded backup that is down when no other way is known. The program never switches a path or changes a device.

## Security

- Only `https://`. A certificate must be trusted by Windows, or be exactly the one whose fingerprint the user confirmed. A changed certificate stops the connection before anything is sent.
- The page inside the window has no network access. All requests go through the program's Rust part, which only knows the `/api` of the confirmed server and does not follow redirects.
- The session token is kept in the Windows Credential Manager and is not visible to the page. Passwords, records and documents are not stored on the computer. Uploads that wait for a connection are in memory only; the program asks before it closes with uploads waiting.
- Passwords, keys and SNMP communities are taken out of text and configuration files before they are sent. Files with private keys are refused. This works by patterns for the usual formats; still, do not put secrets into free text. PDF and Word files are checked on the server only.
- The technical log contains time, request path, result and duration.
- The server decides about accounts and permissions, and separates the clients.

## Synchronisation

The program asks every 15 seconds what changed after the last known position and reloads only those lists. After a failure it waits 5, 10, 20, 40, then 60 seconds. Every new record carries a key, so a repeated request is stored once. If someone else changed a record that you are editing, nothing is overwritten: you see the difference and decide.

## Build and release

The workflow `.github/workflows/client.yml` tests and builds on GitHub's Windows computers. A tag publishes a release:

```powershell
git tag client-v1.0.1
git push origin client-v1.0.1
```

For a new version, change it in `client/desktop/package.json`, `client/desktop/src-tauri/tauri.conf.json` and `client/desktop/src-tauri/Cargo.toml` (then run `cargo check` there, so that `Cargo.lock` follows), and update `client/desktop/RELEASE_NOTES.md`. The workflow refuses a tag that does not match.

**Signing** is ready but needs a code-signing certificate, which has to be bought from a certificate authority. Store the `.pfx` file as Base64 in the repository secret `WINDOWS_CERTIFICATE` and its password in `WINDOWS_CERTIFICATE_PASSWORD`; the next build is signed. Never put the file in the repository.

On your own Windows computer (Node.js 22, Rust, Visual Studio Build Tools with C++): `cd client\desktop; npm ci; npx tauri build`.

## Source

| Part | Place |
|---|---|
| Certificate check, requests, session, log | `client/desktop/src-tauri/core` |
| Window and commands | `client/desktop/src-tauri/src` |
| Requests, retries, conflicts | `client/desktop/src/bridge.ts` |
| Sync engine, upload queue, file checks | `client/desktop/src/sync.ts`, `uploads.ts`, `files.ts` |
| Own pages | `client/desktop/src/pages` |
| Pages shared with the browser client | `client/web/src` |
| Server additions | `server/app/api/desktop.py`, `core/once.py`, `transmission/backup.py`, `ai_engine/profile.py`, `services/configfile.py`, `services/textract.py` |

## Known limitations

- Administration (client accounts, staff users, approval of addresses, backups and restore) stays in the browser client.
- A scanned PDF is stored but not read, because there is no text recognition. Pictures and drawings are stored only.
- The AI reads at most the first 12,000 characters of a text at once and says so.
- A session ends after the time set on the server (12 hours by default); then you sign in again.
- Without a connection you can look at the last loaded data, but not change it. After a restart without a connection there is no data.
- Conflict detection covers the forms that change a record. Interfaces and VLANs entered by hand are saved over the previous value.
- Links that come from device records or neighbour protocols are corrected at the device, not by drawing in the picture.
- Not signed until a certificate is available, so Windows SmartScreen warns.
