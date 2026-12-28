# Test report of the Windows program, 1.2.0 with server 1.5.0

Date: 2026-12-28

1.2.0 adds the update button, voice without a network, answers with one click and the settings of the AI models. On Linux passed: 23 end-to-end tests of the program, 6 of the workflow of 1.4.0, 8 of the assistant with the update ([STATUS.md](STATUS.md)), 17 page tests, 27 tests of the shared pages, 14 Rust tests. One more Rust test loaded the published 1.1.0 installer from the real GitHub and found the right checksum. **The 1.2.0 installer has not been built yet**; GitHub builds it on Windows after the upload and there also runs the installer in the way of the update button over the open program.

GitHub built, installed, started, upgraded and removed 1.1.0 on its own Windows machine and published it.

1.1.0 adds the agent as the first screen and the alert notices. The 23 end-to-end tests, 6 tests of the acceptance workflow and 17 page tests passed on Linux. **The 1.1.0 installer has not been built yet**; what follows about 1.0.1 is the last build that was tested on Windows.

1.0.1 adds the display of warnings and of the save status. The 23 end-to-end tests, the 17 page tests and the 12 Rust tests were repeated with it and passed. The Windows package was tested in Wine with 1.0.0 only.

GitHub built the 1.0.1 installer on its own Windows machine (commit `038f634`), then installed it silently, started the program, installed it again over itself and uninstalled it. All these checks passed, and the end-to-end tests passed there on Linux. The published file matches its checksum and contains a 64-bit program.

**Real** means the real component. **Simulated** devices speak the RouterOS wire format; the **simulated** AI and speech models return prepared answers. Nothing here says anything about real network hardware, the real AI model or real speech recognition.

## Not tested yet

- **Signing in and working in the window on a real Windows.** The pages were tested on Linux, where the same program uses WebKitGTK instead of WebView2. On Windows only installation, start and removal were checked, by a script. A test by a person on Windows 10 and 11 is still needed.
- An upgrade from an older version on real Windows; there was no earlier release to start from.
- Microphone recording in the window (a prepared recording was uploaded), the Windows save dialog, SmartScreen, a signed installer, the installation of WebView2 on a computer without it.
- Real MikroTik, Cisco, Huawei and VSOL devices, Qwen3 and Whisper.

## The 20 required integration tests

Real program, real server API with PostgreSQL and TLS, on Linux (`client/desktop/e2e`, 23 tests, all passed).

| # | Test | Result | Simulated |
|---|---|---|---|
| 1 | Server connection: HTTP refused, unreachable server, unknown certificate, fingerprint, confirmation | passed | |
| 2 | Successful login | passed | |
| 3 | Invalid login | passed | |
| 4 | Suspended account: session ends, reason shown, access returns | passed | |
| 5 | Session expiry; restoration after a restart; password change | passed | |
| 6 | Tenant isolation in the pages and with a forged network number | passed | |
| 7 | Submission of network information | passed | |
| 8 | WireGuard upload | passed | |
| 9 | Secret redaction: key and passwords neither in the page, nor on the server, nor in AI prompts, nor in the log | passed | AI |
| 10 | Document upload, also of 9.5 MB through the installed server | passed | |
| 11 | Voice and text | passed | speech, AI |
| 12 | AI clarification: question, answer, second reading, review, save | passed | AI |
| 13 | Topology: search, filter, WireGuard, selection | passed | devices |
| 14 | Backup path analysis: verified, suggested and none in the window; all four, stale and down in the server tests | passed | devices |
| 15 | Monitoring display, with "not measured" for missing values | passed | devices |
| 16 | Offline and reconnection | passed | |
| 17 | Duplicate upload: same file, lost answer, six requests at the same moment | passed | |
| 18 | Recovery from failed synchronisation; upload that waited is stored once | passed | |
| 19 | Windows installation | passed **in Wine**, see below | Windows |
| 20 | Windows upgrade and uninstallation | passed **in Wine**, see below | Windows |

Also passed: conflict with another user, changes of others arriving without a reload, a changed certificate, no network access and no token for the page, sign-out.

## Windows files

Built here for Windows with the GNU tools; GitHub builds the published version with Microsoft's tools.

| Test in Wine 9 | Result |
|---|---|
| Silent installation: files, Start Menu, desktop shortcut, entry and version in the list of programs | passed |
| Upgrade 1.0.0 to 1.0.1: new version, server address kept | passed |
| Uninstallation: files, shortcuts and entry gone | passed |
| Removal of the stored session, as the uninstaller calls it | started in Wine, effect checked on Linux |
| Core tests compiled for Windows: TLS, certificate rules, paths, cookies, **Credential Manager** | 13 passed |

## Automated tests

| Suite | Result |
|---|---|
| Server | 470 passed |
| Rust core, Linux | 12 passed |
| Desktop pages: requests, keys, conflicts, sync, uploads, redaction | 17 passed |
| Browser client | 21 passed |
| Upgrade of the published server 1.2.0 to 1.3.0, and to 1.3.1, with data, on Ubuntu 24.04 with systemd | passed |
| `client-access` on that server; the program shows the same fingerprint and connects | passed |
| Ruff, ShellCheck, TypeScript, `npm audit`, `pip-audit` | no findings |
| `cargo audit` | nothing in the crates of the Windows program. One medium finding in `zbus`, which only the Linux test build uses |
