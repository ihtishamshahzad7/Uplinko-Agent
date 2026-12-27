Uplinko Agent Client for Windows 10 and 11 (64-bit). Designed by DadaDevourer.

## Install

1. Download `UplinkoAgentClient-1.0.1-x64-setup.exe` below and open it. No administrator rights are needed.
2. This version is not signed with a purchased certificate, so Windows SmartScreen may say "Windows protected your PC". Compare the file with `SHA256SUMS.txt` (`Get-FileHash .\UplinkoAgentClient-1.0.1-x64-setup.exe` in PowerShell), then choose **More info** and **Run anyway**.
3. Start **Uplinko Agent Client**, enter the server address, compare the certificate fingerprint and sign in.

The server must run Uplinko Agent **1.3.1 or newer** (1.3.0 works, but does not save notes from the chat). On the server, `sudo uplinko-agent client-access` prints the address and the fingerprint.

To upgrade, open the newer installer. Your server address and session stay. Uninstalling signs this computer out and changes nothing on the server.

## 1.0.1

- The chat shows whether the server really saved a note. Start a message with "Remember that …" to save one.
- Warnings when a recording or an uploaded document contains a password or key.

## 1.0.0

First version: dashboard, network sites, devices, interfaces, WireGuard, topology, backup intelligence, AI assistant with voice, text and documents, monitoring, alerts, documents and settings. Automatic synchronisation, conflict detection and uploads that survive a lost connection.
