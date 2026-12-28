Uplinko Agent Client for Windows 10 and 11 (64-bit). Designed by DadaDevourer.

## Install

1. Download `UplinkoAgentClient-1.1.0-x64-setup.exe` below and open it. No administrator rights are needed.
2. This version is not signed with a purchased certificate, so Windows SmartScreen may say "Windows protected your PC". Compare the file with `SHA256SUMS.txt` (`Get-FileHash .\UplinkoAgentClient-1.1.0-x64-setup.exe` in PowerShell), then choose **More info** and **Run anyway**.
3. Start **Uplinko Agent Client**, enter the server address, compare the certificate fingerprint and sign in.

The server must run Uplinko Agent **1.4.0 or newer**. Upgrade the server first. On the server, `sudo uplinko-agent client-access` prints the address and the fingerprint.

To upgrade, open the newer installer. Your server address and session stay. Uninstalling signs this computer out and changes nothing on the server.

## 1.1.0

- **Agent** is the first screen: write an instruction, information to store or a question. It works before any network exists. Progress, result, errors and sources are shown, and the work goes on when the program is closed.
- New alerts of all your networks appear on every page, with the recorded backup, and the task bar button blinks. Nothing is sent to an outside service.

## 1.0.1

- The chat shows whether the server really saved a note. Start a message with "Remember that …" to save one.
- Warnings when a recording or an uploaded document contains a password or key.

## 1.0.0

First version: dashboard, network sites, devices, interfaces, WireGuard, topology, backup intelligence, AI assistant with voice, text and documents, monitoring, alerts, documents and settings. Automatic synchronisation, conflict detection and uploads that survive a lost connection.
