# Dependencies

Direct dependencies with the version that was tested. All transitive packages are pinned in `server/requirements.txt` (with hashes) and `client/web/package-lock.json`, and listed in the CycloneDX files in `docs/sbom/`.

## Server (Python)

| Package | Version | License | Used for |
|---|---|---|---|
| [alembic](https://alembic.sqlalchemy.org) | 1.20.1 | MIT | Database migrations |
| [argon2-cffi](https://github.com/hynek/argon2-cffi/blob/main/CHANGELOG.md) | 25.1.0 | MIT | Password hashing |
| [cryptography](https://github.com/pyca/cryptography) | 51.0.1 | Apache-2.0 OR BSD-3-Clause | Encryption of device passwords |
| [defusedxml](https://github.com/tiran/defusedxml) | 0.7.1 | PSFL; Python Software Foundation License | Safe XML parsing for Excel |
| [dnspython](https://www.dnspython.org) | 2.9.2 | ISC | DNS checks |
| [fastapi](https://github.com/fastapi/fastapi) | 0.168.5 | MIT | HTTP API |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | 1.2.1 | MIT; MIT License | Speech to text |
| [httpx](https://github.com/encode/httpx) | 0.29.0 | BSD-3-Clause | Calls to Ollama and LibreNMS |
| [netmiko](https://github.com/ktbyers/netmiko) | 4.8.0 | MIT | Cisco and Huawei command line |
| [openpyxl](https://openpyxl.readthedocs.io) | 3.1.5 | MIT; MIT License | Excel files |
| [paramiko](https://github.com/paramiko/paramiko) | 5.1.0 | LGPL-2.1 | SSH, host key check |
| [psycopg](https://psycopg.org/) | 3.3.11 | LGPL-3.0-only | PostgreSQL driver |
| [pydantic](https://github.com/pydantic/pydantic) | 2.14.4 | MIT | Input validation |
| [pydantic-settings](https://github.com/pydantic/pydantic-settings) | 2.16.4 | MIT | Settings |
| [pypdf](https://github.com/py-pdf/pypdf) | 7.4.2 | BSD-3-Clause | Text of PDF documents |
| [pysnmp](https://pysnmp.com) | 7.1.38 | BSD-2-Clause | SNMP |
| [python-multipart](https://github.com/Kludex/python-multipart) | 0.0.37 | Apache-2.0 | File uploads |
| [SQLAlchemy](https://www.sqlalchemy.org) | 2.1.10 | MIT | Database access |
| [uvicorn](https://uvicorn.dev/) | 0.58.0 | BSD-3-Clause | API server |

## Web client (npm)

| Package | Version | License | Used for |
|---|---|---|---|
| @fontsource/ibm-plex-mono | 6.0.1 | OFL-1.1 | Font |
| @fontsource/ibm-plex-sans | 6.0.1 | OFL-1.1 | Font |
| @tanstack/react-query | 5.108.11 | MIT | Data loading |
| @xyflow/react | 13.1.0 | MIT | Diagrams |
| react | 19.3.1 | MIT | User interface |
| react-dom | 19.3.1 | MIT | User interface |
| react-router-dom | 7.18.8 | MIT | Pages |
| @tailwindcss/vite | 4.3.5 | MIT | Styles (build) |
| @testing-library/react | 16.3.3 | MIT | Tests |
| @vitejs/plugin-react | 6.4.0 | MIT | Build |
| jsdom | 31.3.0 | MIT | Tests |
| tailwindcss | 4.3.5 | MIT | Styles (build) |
| typescript | 7.1.2 | Apache-2.0 | Build |
| vite | 8.4.6 | MIT | Build |
| vitest | 5.1.2 | MIT | Tests |

## Windows program (npm, in addition to the web client's packages)

| Package | Version | License | Used for |
|---|---|---|---|
| @tauri-apps/api | 2.13.0 | Apache-2.0 OR MIT | Calls to the Rust part |
| @tauri-apps/cli | 2.13.1 | Apache-2.0 OR MIT | Build |

## Windows program (Rust)

All crates are pinned in `client/desktop/src-tauri/Cargo.lock`.

| Crate | Version | License | Used for |
|---|---|---|---|
| [keyring](https://github.com/hwchen/keyring-rs.git) | 3.6.3 | MIT OR Apache-2.0 | Windows Credential Manager |
| [reqwest](https://github.com/seanmonstar/reqwest) | 0.13.5 | MIT OR Apache-2.0 | HTTPS requests |
| [ring](https://github.com/briansmith/ring) | 0.17.14 | Apache-2.0 AND ISC | Fingerprint |
| [rustls](https://github.com/rustls/rustls) | 0.23.49 | Apache-2.0 OR ISC OR MIT | TLS |
| [rustls-platform-verifier](https://github.com/rustls/rustls-platform-verifier) | 0.7.1 | MIT OR Apache-2.0 | Certificate check of Windows |
| [serde](https://github.com/serde-rs/serde) | 1.0.230 | MIT OR Apache-2.0 | Data formats |
| [serde_json](https://github.com/serde-rs/json) | 1.0.157 | MIT OR Apache-2.0 | Data formats |
| [tauri](https://github.com/tauri-apps/tauri) | 2.13.1 | Apache-2.0 OR MIT | Window, commands, installer |
| [tauri-build](https://github.com/tauri-apps/tauri) | 2.8.1 | Apache-2.0 OR MIT | Build |
| [tauri-plugin-dialog](https://github.com/tauri-apps/plugins-workspace) | 2.9.0 | Apache-2.0 OR MIT | Save dialog |
| [tauri-plugin-single-instance](https://github.com/tauri-apps/plugins-workspace) | 2.5.5 | Apache-2.0 OR MIT | One running program |
| [time](https://github.com/time-rs/time) | 0.3.55 | MIT OR Apache-2.0 | Dates |
| [x509-parser](https://github.com/rusticata/x509-parser.git) | 0.18.1 | MIT OR Apache-2.0 | Shows the certificate |

## Container images and models

| Item | Version | License |
|---|---|---|
| python | 3.12.16-slim-bookworm | PSF-2.0 |
| node (build only) | 22.24.0-alpine | MIT |
| nginx | 1.30.9-alpine | BSD-2-Clause |
| postgres | 16.16-alpine | PostgreSQL |
| ollama/ollama | 0.40.25 | MIT |
| qwen3:1.7b | current Ollama tag | Apache-2.0 |
| qwen3:4b-instruct | current Ollama tag | Apache-2.0 |
| Systran/faster-whisper-small | current | MIT |

## Considered and not used

- **NetBox**: its data model was the reference; the product itself is not needed.
- **RouterOS-api, librouteros**: replaced by a small in-house client (license and read-only control). It speaks the binary API, which exists in RouterOS 6 and 7; the REST API exists only from 7.1.
- **LibreNMS**: optional integration over its API, not bundled.

## Vulnerability review

`npm audit` and `pip-audit` report no known vulnerability on 2026-12-27. The CI workflow repeats both on every push.
