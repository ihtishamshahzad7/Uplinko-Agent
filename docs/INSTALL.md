# Upload, install and operate

Replace `YOUR-ACCOUNT` with your GitHub name in the commands below. It is the only thing to fill in.

## 1. Upload to GitHub from Windows

1. On github.com create a new, empty repository named `uplinko-agent`. Choose **Private**. Do not add a README there.
2. Install Git if needed: `winget install Git.Git`
3. In PowerShell:

```powershell
cd "PATH\TO\Uplinko agent"
git init -b main
git add .
git commit -m "Uplinko Agent 1.3.1"
git tag v1.3.1
git remote add origin https://github.com/YOUR-ACCOUNT/uplinko-agent.git
git push -u origin main --tags
```

Use Git rather than dragging files into the web page: the web page takes at most 100 files at once and can skip names that start with a dot.

Optional automatic tests: if `.github/workflows/ci.yml` is in the folder, GitHub runs all tests and a complete installation on a fresh Ubuntu 24.04 machine after every push (see the *Actions* tab). The program works without that file.

## 2. Install on Ubuntu Server 24.04

```bash
sudo apt update && sudo apt install -y git
git clone --branch v1.3.1 https://github.com/YOUR-ACCOUNT/uplinko-agent.git
cd uplinko-agent
sudo bash install.sh
```

The whole application uses one port, 443 unless you choose another with `--port 8443`. The address is then `https://SERVER-IP:8443`. Administrators and clients use the same address.

For a private repository, Git asks for your user name and a personal access token (GitHub: Settings, Developer settings, Fine-grained tokens, read access to *Contents* of this repository).

The server needs outgoing HTTPS to: Ubuntu mirrors, docker.io, pypi.org, registry.npmjs.org, ollama.com and huggingface.co. After installation it runs without internet.

| Path | Content |
|---|---|
| `/opt/uplinko-agent` | program |
| `/etc/uplinko-agent/uplinko.env` | settings and secrets (root only) |
| `/etc/uplinko-agent/certs` | HTTPS certificate |
| `/etc/uplinko-agent/backup.key` | key for the backups; copy it to another machine |
| `/var/backups/uplinko-agent` | newest 14 encrypted backups, written daily at about 02:40 |
| `/var/log/uplinko-agent-install.log` | installation log |

**Trusted certificate:** run the installer with `--domain NAME --email ADDRESS`. The name must point to this server and port 80 must be reachable from the internet; it is opened for this and redirects everything else. Renewal is automatic.

**Your own certificate:** replace `server.crt` and `server.key` in the certs folder, run `sudo touch /etc/uplinko-agent/certs/.custom`, then `sudo uplinko-agent restart`.

**Device logs:** add `--syslog-port 514` to receive syslog from known devices. Forward this port from the internet never; see [PROTOCOLS.md](PROTOCOLS.md).

**Access from the internet**, if clients connect from outside:

1. On the router in front of the server, forward only the application port (TCP) to the server. Do not forward SSH, 5432 or 11434; the database and the AI have no published port anyway.
   MikroTik example, with your WAN interface and addresses: `/ip firewall nat add chain=dstnat in-interface=ether1 protocol=tcp dst-port=8443 action=dst-nat to-addresses=10.0.0.5 to-ports=8443`
2. Use a trusted certificate (`--domain`, or your own). With the self-signed certificate, clients see a browser warning and cannot tell a fake server from yours.
3. Safer where possible: let clients connect over WireGuard and do not forward the port at all, or allow only their public addresses.

**Microphone:** browsers allow it only over HTTPS. Accept the certificate warning once, or use your own certificate.

## 3. Upgrade

From 1.5.0 on, an administrator does it in the program: **Settings, Server version**. On the server itself:

```bash
cd uplinko-agent && git pull
sudo bash scripts/upgrade.sh
```

Back to the version before, with the records of today: `sudo uplinko-agent rollback`.

A backup is written first. Data, secrets and settings stay. If the build fails, the running version stays in place.

Version 1.0.0 also used port 80. To go to a single port: `sudo bash scripts/upgrade.sh --http-port off`. To change the port at the same time, add `--port 8443`.

## 4. Restore

In the web page: Backup and restore. On the server:

```bash
sudo uplinko-agent restore /var/backups/uplinko-agent/uplinko-YYYYMMDD-HHMMSS.tar.gpg
```

On a new server, install first, then add `--key-file /path/to/the/old/backup.key`.

## 5. Settings

Edit `/etc/uplinko-agent/uplinko.env`, then run `sudo uplinko-agent start`. After changing a model name, run `sudo uplinko-agent models`.

- AI too slow in a virtual machine: `grep -c avx2 /proc/cpuinfo` must not be 0. In Proxmox set the processor type of the VM to `host`, shut it down and start it.
- AI too slow: `sudo uplinko-agent test-ai` shows where the time goes, `sudo uplinko-agent benchmark --choose` finds the best models for this server, `sudo uplinko-agent tune` fits memory and threads again (for example after the server got more). `AI_TUNED=off` keeps settings made by hand.
- Speech not accurate enough: `WHISPER_MODEL=medium` or `large-v3`. Compare with `sudo uplinko-agent test-voice recording.m4a`, which also prints the time taken. Do not use a `turbo` model: the text is always English, and turbo cannot translate other languages.
- Monitoring intervals and limits are set in the web page under Settings, for each network.
- `sudo uplinko-agent benchmark --models qwen3:1.7b,qwen3:4b-instruct` tests AI models with 38 cases and prints right, wrong and the time.
- Which models are used, and in which order, is set in the program under Settings, AI models.
- `EMBEDDING_MODEL=off` turns the search by meaning off.
- LibreNMS: set `LIBRENMS_URL` and a read-only `LIBRENMS_TOKEN`. Its device status is then shown as extra evidence.

## 6. Problems

| Sign | What to do |
|---|---|
| "Port 443 is already used" | `sudo bash install.sh --port 8443` |
| Build failed | Read the end of the installation log; usually one of the hosts above is blocked. Run the installer again |
| Forgotten admin password | `sudo uplinko-agent reset-admin` |
| Device: "not inside the group's authorized networks" | Add its network under Networks; for a client account, approve it under Client accounts |
| Device: "certificate changed" or "host key changed" | If you replaced the device or its certificate, an administrator presses *Forget it* on the device page. If not, investigate first |

## 7. Remove

`sudo uplinko-agent uninstall` keeps the data. `sudo uplinko-agent uninstall --delete-data` deletes it after confirmation; backups stay.
