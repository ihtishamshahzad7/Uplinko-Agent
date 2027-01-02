Uplinko Agent Client for Windows 10 and 11 (64-bit). Designed by DadaDevourer.

## Install

1. Download `UplinkoAgentClient-1.5.0-x64-setup.exe` below and open it. No administrator rights are needed.
2. This version is not signed with a purchased certificate, so Windows SmartScreen may say "Windows protected your PC". Compare the file with `SHA256SUMS.txt` (`Get-FileHash .\UplinkoAgentClient-1.5.0-x64-setup.exe` in PowerShell), then choose **More info** and **Run anyway**.
3. Start **Uplinko Agent Client**, enter the server address, compare the certificate fingerprint and sign in.

The server should run Uplinko Agent **1.8.0** or newer. With 1.4.0 the program works, but without the new abilities of the agent. Upgrade the server first. On the server, `sudo uplinko-agent client-access` prints the address and the fingerprint.

From this version on, updating is one click: **Settings, Program version, Update now**, or the notice at the top of every page. The program loads the installer from these releases, compares its checksum, installs it and opens again. Your server address and session stay. Uninstalling signs this computer out and changes nothing on the server.

## 1.5.0

- **A conversation looks like one**: your words and the answer, without a card, without "Pending" and "One moment...". Cards are only for real work.
- **You can go on writing at once.** Several messages in a row stand there immediately and are answered in order.
- Needs server 1.8.0; with an older one the program works as before.

## 1.4.0

- **Answers appear while the AI model writes them**, with the time they took. Needs server 1.7.0; with an older one the program works as before.
- Administrators choose the model for conversation, under Settings, AI models.

## 1.3.0

- **Two-factor sign-in** with an authenticator app, and a list of the places where you are signed in, under Settings. Needs server 1.6.0.
- Stored secrets can be replaced, but not viewed any more.

## 1.2.1

- A greeting or ordinary talk is shown as conversation, not as a completed task.
- If the AI model of the server is missing or not running, the first page says so, and what to do.

## 1.2.0

- **Update button** for this program, and for administrators also for the server.
- **Speak** and attached recordings (WAV, MP3, M4A, OGG, WebM) work. In all earlier versions every recording was refused by the server; the server needs 1.5.0 for the correction.
- The agent asks when it is not sure, and its questions can be answered with one click. A running instruction can be stopped.
- Administrators choose the AI models and their order, and test each one.

## 1.1.0

- **Agent** is the first screen: write an instruction, information to store or a question. It works before any network exists. Progress, result, errors and sources are shown, and the work goes on when the program is closed.
- New alerts of all your networks appear on every page, with the recorded backup, and the task bar button blinks. Nothing is sent to an outside service.

## 1.0.1

- The chat shows whether the server really saved a note. Start a message with "Remember that …" to save one.
- Warnings when a recording or an uploaded document contains a password or key.

## 1.0.0

First version: dashboard, network sites, devices, interfaces, WireGuard, topology, backup intelligence, AI assistant with voice, text and documents, monitoring, alerts, documents and settings. Automatic synchronisation, conflict detection and uploads that survive a lost connection.
