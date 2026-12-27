# Protocols

Everything here only reads. Every address must be inside a network that an administrator approved.

## Reading a device

| Method | Devices | Reads | Security |
|---|---|---|---|
| RouterOS API over TLS (8729) | MikroTik | everything, including traffic, routes, ARP and bridge VLANs | encrypted, certificate pinned |
| RouterOS API (8728) | MikroTik | the same | clear text; only inside a tunnel |
| SSH (22) | MikroTik, Cisco IOS, IOS XE and NX-OS, Huawei VRP, Huawei OLT | Cisco: interfaces, VLANs, LLDP, CDP, routes. MikroTik: no traffic counters. Huawei VRP: interfaces, VLANs, LLDP, load. Huawei OLT: version and boards only | encrypted, host key pinned |
| SNMPv3 (161) | any vendor | see below | encrypted with authPriv; preferred for OLTs |
| SNMP v2c, v1 (161) | any vendor | the same; v1 has no 64-bit counters | community in clear text |
| Telnet (23) | old Cisco and Huawei devices | as SSH | clear text; needs two approvals |
| Ping | any | reachability, loss, round-trip time | |

**SNMP** reads names, descriptions, state, speed, traffic, errors and discards of interfaces (IF-MIB), addresses, VLANs (Q-BRIDGE-MIB), LLDP neighbours, processor and memory (HOST-RESOURCES-MIB). Vendor profiles add temperature, serial number, CDP neighbours and ONT counts for MikroTik, Cisco, Huawei VRP and Huawei OLT. VSOL has no profile yet, so it gives the standard values. A profile is a JSON file; see `server/app/connectors/snmp/profile_files/README.md`.

SNMPv3 algorithms: SHA-256, SHA-512, SHA-1 or MD5 with AES-128, AES-256 or DES. The default is SHA-256 with AES-128. The weak ones are used only if you choose them for that device.

**Telnet** needs an administrator to do both: list the device's network as isolated (private, at most /20), and approve the device. A changed address ends the approval.

Each device can have its own interval, timeout and number of retries.

## Checking a service

| Check | Tests | Fails if |
|---|---|---|
| Ping | loss, round-trip time | no reply |
| TCP | the port accepts connections | refused or silent |
| HTTP, HTTPS | status code, expected text, time | wrong status or text. Redirects are reported, not followed |
| TLS certificate | expiry, chain, host name, key, protocols, weak ciphers | no TLS 1.2 or 1.3 connection. Certificate problems raise their own alerts |
| DNS | the answer of one server, UDP and TCP | error, no record, or a different answer than expected |
| NTP | clock difference, stratum | no valid answer. A wrong or unsynchronized clock counts as degraded |

An outage is reported after the number of failures you set, 3 by default.

**Certificates.** Expiry gives an alert 30 days before (adjustable), stronger at 14 and 3 days, and creates a reminder. When a new certificate appears, the reminder is closed and a new one is planned. *Find certificates* tests the usual TLS ports of addresses that are already recorded; it never scans a range. Our own connections use TLS 1.2 and 1.3 only. Whether a server still accepts TLS 1.0 or 1.1 is found with a bare greeting; no session with an old protocol is opened.

## Device logs (syslog)

Off by default. `sudo bash install.sh --syslog-port 514` opens the port for UDP and TCP; `--syslog-port off` closes it. A message is kept only if its sender's address belongs to exactly one device in an approved network. Passwords in messages are removed. A device may send about 50 messages per second for long and 1000 in a burst. Syslog over TLS is not supported; use a tunnel over untrusted networks.

## Schedule and history

One central schedule collects everything. Each target has one row with a lease, so it is never read twice at the same time, also not when somebody presses *Read device now*. After a crash the lease is released. A device that refuses the login is tried less and less often, so its account is not locked. A target without a success for five intervals (at least five minutes) is marked stale.

Traffic and device values are stored every 5 minutes and kept for 90 days, both adjustable. Plan roughly 150 bytes for each interface and sample: 1000 active interfaces need about 4 GB in 90 days.
