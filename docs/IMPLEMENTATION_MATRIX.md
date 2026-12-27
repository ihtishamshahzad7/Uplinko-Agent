# Implementation matrix

## 1.2.0: protocols, certificates and central schedule

*Simulated* means tested against software that speaks the real protocol, not against the named hardware.

| Requirement | State | Evidence |
|---|---|---|
| A. English only | complete | `app.test.tsx`: no language choice, no other script |
| B1. SNMP v1, v2c, v3 | complete, real devices unverified | `test_snmp_v1_and_v2c`, `test_snmpv3_algorithms` against a real Net-SNMP agent |
| B2. SSH | complete for MikroTik, Cisco, Huawei VRP; **partial** for Huawei OLT (version and boards) | `test_mikrotik_over_ssh`, `test_huawei_vrp`, `test_huawei_olt_session_sends_no_configuration` |
| B3. Telnet, restricted | complete, real devices unverified | `test_cisco_over_telnet`, `test_telnet_needs_two_approvals_of_an_administrator` |
| B4, C. TLS engine | complete; no STARTTLS, no revocation check | `test_certificate_*`, `test_old_protocols_and_weak_ciphers_*`, `test_certificate_life` against real OpenSSL servers |
| B5. ICMP | complete | `test_ping_check` |
| B6. HTTP and HTTPS | complete | `test_http_check`, `test_https_check_includes_the_certificate` |
| B7. RouterOS API | complete since 1.0.0, real router unverified | `test_connectors.py` |
| B8. Syslog | complete over UDP and TCP; no TLS | `test_syslog_*` |
| B9. LLDP and CDP | complete over SNMP, Cisco and Huawei VRP command line; MikroTik neighbours over API and SSH | `test_snmp_v1_and_v2c`, `test_huawei_vrp` |
| B10. DNS and NTP | complete | `test_dns_check` (Unbound), `test_ntp_against_chrony` |
| D. SNMP engine | complete; **partial** vendor profiles: none for VSOL; Huawei, Cisco and MikroTik values unverified on hardware | `test_snmp_vendor_profiles`, `test_history_is_kept_and_old_values_are_removed` |
| E. Read-only, approved addresses, encryption, isolation | complete | `test_nothing_but_read_commands_can_leave`, `test_only_approved_addresses`, `test_every_route_refuses_the_other_client`, `test_database_*` |
| F. Central schedule | complete | `test_scheduler.py` |
| G. Real MikroTik, Cisco and OLT | **not done**: no hardware available | see the acceptance test in TEST_REPORT.md |

## 1.1.0: central server for many clients

| Requirement | Where | State |
|---|---|---|
| One address, one port, one web application | `docker-compose.yml`, nginx, `install.sh --port` | complete |
| Accounts: create, generated password, suspend, disable, reset, permissions, activity | Client accounts | complete |
| Clients cannot reach administrator functions | role `client`, `auth/deps.py` | complete, tested on every route |
| Isolation in the API and the database | `tenant_id` on every record, row-level security | complete |
| Organization, sites, devices, interfaces, VLANs, LANs, services, paths, WireGuard peers | workspace pages | complete |
| Excel and CSV, voice | as in 1.0.0, per account | complete |
| Notes, documents, incidents, own fields, change history | Records | complete; text search in plain text and Excel files, not in PDF or Word |
| Encrypted secrets | Secrets | complete |
| Memory and answers from the client's own records | 23 tools, saved chats, retention | complete; answers of the real model not tested |
| Reminders on the server | worker | complete; shown in the web page, no e-mail or SMS |
| Monitoring while clients are signed out | worker | complete |
| Separate desktop program | | not built, as specified |

## 1.0.0

Audit of the preview build against the Server V1 specification, and what was done.

| Feature | Before | Missing work found | Now |
|---|---|---|---|
| Backend | working | alerts, settings, health and backup API | complete |
| Database | 28 tables, group isolation | organizations, permissions, alerts, history, failover checks, settings; one transmission per client | complete, migration `0002` keeps old data |
| AI | 12 of 13 tools useful for single clients | outages, affected clients, backup check, changes since healthy, all groups | 18 tools |
| Voice | complete workflow | usual language as a setting, benchmark command | complete; real model not run yet |
| Excel | fixed template only | column mapping, sheets, device inventory, conflicts, source reference | complete |
| MikroTik | read-only | bridges, ARP, counters, route lookup | complete |
| Cisco | read-only | counters, route lookup; accepted outdated SSH algorithms | complete, modern SSH only |
| SNMP | v2c, no VLANs | v3 with encryption, VLANs, counters | complete |
| WireGuard | handshake, consistency | alerts, use as path evidence, limit per group | complete |
| Topology | per path and group | several transmissions, start and end, confirmed or not, overview map | complete |
| Monitoring | ports only | VLAN, route, end-to-end test, ping cross-check, retries, confidence | complete |
| Primary and backup | two separate states | joint result, immediate backup check, recommended action, history | complete |
| Alerts | none | whole lifecycle | complete |
| Security | strong | permissions, known SSH weakness, restricted backup service | complete |
| Installer | tested with a simulated systemd | parallel build failure, trusted certificate, firewall advice, real systemd and reboot test | complete |

## Open-source projects

| Project | Decision |
|---|---|
| Ollama, Qwen3 8B | integrated as the local AI service |
| Faster-Whisper | integrated as a library |
| Netmiko, NTC templates | integrated for Cisco |
| PySNMP | integrated |
| React Flow | integrated for diagrams |
| FastAPI, SQLAlchemy, Alembic, PostgreSQL, nginx | integrated |
| LibreNMS | optional, over its API |
| NetBox | data model studied, product not installed |
| RouterOS-api | evaluated, not used: the small in-house client can send only listed read commands and also works with RouterOS 6 |

The Windows program has its own matrix: [CLIENT_API_MATRIX.md](CLIENT_API_MATRIX.md).
