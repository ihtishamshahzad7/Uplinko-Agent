# Security

## Protections

- Passwords: Argon2id, at least 12 characters, temporary passwords must be changed. Sign-in attempts are limited.
- Sessions: random token, stored hashed, in an HttpOnly, Secure, SameSite=Strict cookie. Changing requests need a header that other sites cannot send.
- Roles: administrator, engineer, operator (acknowledges alerts), viewer, each with stored permissions. Client accounts have a role of their own that can never hold administrator permissions. The account and the network of every record are checked in the API and again by PostgreSQL row-level security; a trigger sets the account of a record, so a request cannot choose it. The application's database role is not the owner and cannot bypass it.
- Suspending or disabling an account ends its open sessions at once.
- Client secrets (WireGuard keys, passwords) are encrypted, left out of lists, searches, exports and AI tools, and shown only after the password is entered again. Each view is recorded. Keys typed into notes, own fields or chats are refused or removed.
- Device passwords are encrypted (Fernet) and never returned. Changing a device's address deletes its saved password.
- Device identity: SSH host keys and RouterOS certificates are pinned on first contact. If one changes, the password is not sent.
- Devices are contacted only inside networks that an administrator authorized. Clients can only request addresses, and an overlap with another account is pointed out.
- Connectors have a fixed list of read commands. There is no write command in the code. On SSH and Telnet sessions a filter at the connection refuses everything except read and terminal commands, also what the SSH library would send by itself.
- Service checks connect to exactly the approved address that was found, so a changed DNS answer cannot redirect them. The server's own database, AI and web containers cannot be reached by a check, even if a wide network is approved.
- Telnet needs an isolated network and an approval for each device, both from an administrator.
- Log messages are kept only from known devices; passwords in them are removed.
- The AI has 27 typed, audited, read-only tools. It has no SQL, shell or device access, and it never sees stored credentials or keys. Before any text goes to the model, the search, a chat history or a log, passwords, keys, SNMP communities and tokens are taken out of it (`core/redact.py`).
- **Limits of this detection:** it works with patterns. It recognises the usual forms of MikroTik, Cisco, Huawei and SNMP configurations, "password is …" and similar sentences, also in Roman Urdu. A password that nothing announces ("use Falcon77 there") cannot be recognised. The uploaded file itself is stored unchanged, and a note keeps what you type into it. So upload configurations without secrets (`/export hide-sensitive` on RouterOS 6, plain `/export` on RouterOS 7).
- Texts stored before 1.3.1 stay as they are until you run `sudo uplinko-agent redact-secrets --apply`. Older backups still contain them: change every password that was exposed.
- An instruction to the agent may contain logins. They are taken out and encrypted in the first step. A password that nothing announces cannot be recognised, so write "password …", "community …" or "user/password".
- If an administrator gives the agent a device with its login, the server is allowed to contact that one address (/32), and says so. For a client account the address is only requested. Addresses from documents, neighbours or the AI model are never allowed this way.
- Private notes and instructions are readable only by their owner in the program and its API, enforced by a database policy. Somebody with root access to the server can still read the database.
- If a recording contains a spoken password, the recording is deleted, the text is cleaned and the user is warned.
- WireGuard private and preshared keys: configuration files are parsed in the browser and secrets are dropped there. The host's status reader removes them before writing.
- Containers run without capabilities where possible, with a read-only file system, as a normal user (api, worker). The database and Ollama have no published port.
- Backups are encrypted with AES-256.
- Backup and restore from the web page: the web container can only leave a small request file. A host service accepts only backup, restore, update and the loading of the models, and only names of existing backups. A restore and an update need the administrator's password again.
- **Updates**: the server and the Windows program load only from the releases of this one project on GitHub, over HTTPS, and only a newer version. The server makes and compares a backup first. The Windows program compares the SHA-256 checksum of the installer with the one in the release.
- **The AI model executes nothing.** It proposes steps; the server checks permissions and that every name, address and number was written by the person or is stored. Otherwise it asks. Deleting always needs a yes to the exact record.
- **Language models outside your network** are off. If an administrator adds one, it must be marked as external, and it is left out of everything that contains records, instructions or preferences. Its key is stored encrypted and never shown.
- **Two-factor sign-in** (TOTP, RFC 6238) is optional, or required by the administrator. The key is stored encrypted, recovery codes only as hashes, and each code works once. It is asked for only after the right password. Who has root on the server can turn it off for anybody.
- **Stored secrets cannot be read back** over the program, by nobody. Who has root on the server has the key of the encryption.
- Personal memory, reminders from the chat and the search index of private notes have the same database policy as private notes: only the owner can read them, not an administrator either.

## Your part

- If clients connect from the internet, forward only the application port and use a trusted certificate; see docs/INSTALL.md. Otherwise keep it inside your network or VPN.
- Copy `/etc/uplinko-agent/backup.key` to a safe place.
- Use a separate read-only account on every device.
- Docker publishes ports before UFW rules apply, so UFW alone does not restrict the web page. Restrict the application port on the router or firewall in front of the server.

## Known, accepted risks

- **The administrator sees client data**, and holds the server key that decrypts secrets. Tell your clients. Secrets protect against leaks through lists, logs, exports and the AI, not against the person who runs the server.
- **Whoever controls the GitHub project controls the updates.** Releases are not signed with a key of their own. Protect the GitHub account with two-factor sign-in.
- **Old Cisco software.** SSH servers that offer only SHA-1 are refused on purpose. See docs/DEVICE_SETUP.md for alternatives.
- **First contact is trusted.** The key a device shows the first time is accepted. Make the first connection over a trusted path.
- **SNMP v1 and v2c, Telnet and syslog** have no encryption. Use them only inside a management network or tunnel. The sender of a UDP log message can be forged.
- **Weak SNMPv3 algorithms** (MD5, SHA-1, DES) are available for old devices, but only if chosen for that device.
- **Self-signed certificate** by default. Install your own to remove the browser warning.

## Report a problem

Report security problems privately to the owner of this repository, not in a public issue.
