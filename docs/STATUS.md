# Status of server 1.8.1 with Windows program 1.5.0

## The processor decides the speed (1.8.1)

The first report from a real server (16 virtual processors of the type "QEMU Virtual CPU") was correct in 8 of 8 tests but too slow in 4: 12.8 s until the first words of a short talk. That virtual processor does not pass on AVX2 and FMA. The same test here, same model, 2 cores, only these instructions switched off and on:

| | Without AVX2 | With AVX2 |
|---|---:|---:|
| The model reads | 16 tokens/s | 146 tokens/s |
| The model writes | 3.6 tokens/s | 13.7 tokens/s |
| "I am fine, how about you?", first words | 9.7 s | 1.7 s |
| Instruction in free words | 28.8 s | 7.1 s |
| Within the time targets | 5 of 8 | 8 of 8 |

Full outputs: [without](acceptance/1.8.1-without-avx2.txt), [with](acceptance/1.8.1-with-avx2.txt). Not tested: the same change on the real server.

## Conversation apart from work (1.8.0)

Measured on a complete installation that was upgraded from 1.6.0 (Docker, PostgreSQL, nginx, the real AI process, real Ollama, two separate real Qwen3 0.6B models, **2 processor cores**): [full output with the log](acceptance/1.8.0-test-ai.txt).

| Message | First words, alone | First words, while the other model plans for the same person | Waited in a line | Task created |
|---|---:|---:|---:|---|
| Hello. | 0.7 s | 1.2 s | 0.0 s | no |
| It's me, Ehtisham. | 0.9 s | 1.6 s | 0.0 s | no |
| Founder of Uplinko Tech. | 0.0 s | 0.1 s | 0.0 s | no |
| How are you? | 1.1 s | 1.9 s | 0.0 s | no |
| What do you know about my organization? | 0.1 s | 0.1 s | 0.0 s | no |

In the window of the program: [three messages sent without waiting](acceptance/1.8.0-three-messages.png), [beside a collection](acceptance/1.8.0-beside-work.png), [times](acceptance/1.8.0-window.txt). The device of that collection is SIMULATED: it accepts the connection and says nothing.

**Not tested:** the models qwen3:1.7b and qwen3:4b-instruct, your server, and real network devices. `sudo uplinko-agent test-ai` runs all of these messages on your server.

## Speed (1.7.0)

**Before and after**, same machine (2 processor cores), same real Ollama 0.40.25 and same real model (Qwen3 0.6B), so the difference is the program alone:

| Message | 1.6.0 | 1.7.0 |
|---|---:|---:|
| Hi (first message) | 4.3 s | 0.9 s |
| I am fine, how about you? | 33.9 s | 1.6 s |
| I had a really long day at the office | 11.0 s | 1.7 s |
| please arrange a place for our Multan people, name it Multan Team | 12.0 s | 6.1 s |
| What is the difference between OSPF and BGP? | 63.6 s | 5.8 s |

The eight required tests ran on a complete installation (Docker, PostgreSQL, the real AI process, real Ollama): 8 of 8 correct and within the targets, before and after a restart of the AI service, [full output with tokens, times and logs](acceptance/1.7.0-test-ai.txt). In the window of the program: [times](acceptance/1.7.0-window.txt), [picture while it writes](acceptance/1.7.0-writing.png).

Memory: with less memory than the model needs, the same model wrote 3.5 instead of 26 tokens per second and loaded in 7.7 instead of 1 second.

**Not tested: qwen3:1.7b and qwen3:4b-instruct themselves, and your server.** Their files cannot be loaded at the place where this was built; the 0.6B model is the largest that could be had, and it is too weak for planning (10 to 13 of 40 plans right). They were chosen by their size, not by a measurement. Your server measures them: `sudo uplinko-agent test-ai`, and `sudo uplinko-agent benchmark --choose`, which takes others if they are better there, for example `--add llama3.2:3b,gemma3:4b`. DeepSeek-R1 in small sizes thinks before every answer and is therefore slow in conversation; the benchmark reports that.

## Sign-in and secrets (1.6.0)

Tested in the real program against the real server, [database output](acceptance/1.6.0-evidence.txt), pictures: [turned on](acceptance/1.6.0-two-factor.png), [sign-in](acceptance/1.6.0-sign-in.png). The codes were calculated with the published algorithm and its test values; the QR code was read by a decoder. **Not tested: a real phone.**

## Conversation (1.5.1)

Until 1.5.0, "hi" was caught by a rule and answered with a fixed text; the AI model was never asked. Now:

| Test | Result | How |
|---|---|---|
| "Hi", "Good morning, how are you?" | Written by the model, different each time, nothing created | **Real model** SmolLM2-135M through the program, [evidence](acceptance/1.5.1-real-model.txt), [picture](acceptance/1.5.1-chat.png). It is a very small model and only shows that request, answer and record are real; the quality on your server comes from Qwen3 |
| "What do you know about my network?" | Stored devices, states, interfaces, connections | database, simulated routers |
| "Create a group called KT" | Record, read back | database |
| "Collect my network information" | Devices read | simulated routers |
| "What did I tell you yesterday?" | Own messages and notes of that day; another person gets nothing | database |
| AI service not running, model not installed, empty answer | The real reason and the command that helps | [picture](acceptance/1.5.1-no-model.png) |

**Conversation needs the AI model on the server: `sudo uplinko-agent models`.** Without it the agent says so.

## Status of server 1.5.0 with Windows program 1.2.0

Date: 28 December 2026. This page answers the development directive "Personal, Organizational and Network Intelligence Agent". **Working** means that a test of the finished program passed. What was simulated is named.

**Not tested by anybody yet:** real MikroTik, Cisco, Huawei or VSOL devices; the real Qwen3 and Whisper models with your words; a person using the window on a real Windows computer. Neither the model files nor such devices can be reached from the place where this was built. Section 5 has the commands that test the models on your server.

## 1. What was wrong in 1.4.0

Measured on an installation of the 1.4.0 that is on GitHub, before the upgrade:

| Instruction | 1.4.0 | 1.5.0, same installation after the upgrade |
|---|---|---|
| Create a group called KT \| MSG009 \| TP Support, location Sargodha, Pakistan. | Kept as a note | Group record with name, code, description, location, network |
| Add the new router to that site | Kept as a note | "Core-R1 now belongs to the site Sargodha." |
| Why is Core-R1 slow and what should I check? | Printed the device card | Compares states, connections, ports, errors and changes; names a cause, how sure it is, and the next checks |
| A recording in any format | Refused: "could not be read" | Read by the real speech library: WAV, MP3, M4A, OGG, WebM |

**The voice error was a mistake of mine.** The pinned version of the audio library (PyAV 19) does not fit the speech library, so every recording failed in all versions. The tests had replaced the speech library, and the error message hid the reason. The server now decodes recordings itself, the tests use the real library, and each problem has its own message.

## 2. The mandatory tests

In the real Windows program (built for Linux) against the real server with TLS and PostgreSQL, from an empty installation, **without any AI model**: `E2E_TEST=test_assistant.py client/desktop/e2e/run.sh`. SQL output and API answers: [evidence.txt](acceptance/1.5.0-evidence.txt).

| Test | Result | Proof |
|---|---|---|
| A: create the group | Passed | [picture](acceptance/1.5.0-a-group.png); table `device_groups`: 1 row; table `notes`: 0 rows |
| B: remember a preference | Passed: personal, private, found after a restart, given to the AI model in later questions | table `notes`: scope personal, category preference |
| C: collect everything | Passed with 3 simulated routers; 1 neighbour found | [picture](acceptance/1.5.0-c-collected.png) |
| D: show all devices | Passed, unknown values are named | [picture](acceptance/1.5.0-d-devices.png) |
| E: test A by voice | Passed: same record, same way through the server. The WebM recording is really decoded; **the recognised words are simulated** | [picture](acceptance/1.5.0-e-heard.png) |
| F: restart program and server | Passed: everything there, repeated instruction makes no second record | [picture](acceptance/1.5.0-f-after-restart.png) |
| G: other people | Passed: an engineer of another network sees neither the group nor the preference; a colleague of the same network sees the group, not the preference; an administrator does not see the preference either | [picture](acceptance/1.5.0-g-colleague.png) |
| Reasoning about an outage | Passed | [picture](acceptance/1.5.0-why.png) |
| Update button | Passed up to the start of the installer: finds the version, refuses a changed file, loads the right one, closes the program. The releases page was a local stand-in; loading and checking also passed with your real release 1.1.0 | [picture](acceptance/1.5.0-update.png) |

## 3. Status by requirement

| Requirement | Status | Notes |
|---|---|---|
| Understands an instruction and carries it out as steps | Working by rules for usual wording in English and Roman Urdu | Groups, sites, organizations, devices, logins, connections, backups, VLANs, WireGuard, assignment, reminders, preferences, collecting, monitoring, deleting. Several in one message |
| Free wording, Urdu script, unusual wording | Partial | The AI model makes a plan, the server checks and carries it out. Tested with scripted answers of the model; quality with the real one: run the benchmark |
| Does not turn unknown requests into notes; asks | Working | One question stays open and is answered by the next message or a click, also after a restart |
| Persistent tasks: plan, step, result, question, error, attempts, times | Working | Survive a restart; a repeated run makes no second record; can be stopped |
| Context: "that site", "the new switch", "them" | Working for the last twelve hours | More than one candidate: it asks |
| Personal, organizational, network knowledge with categories and source | Working | Personal: only the owner, enforced by the database. The category is chosen by rules or the model |
| Search by words, by meaning, by relation | Partial | Words and relations work. By meaning needs the model `bge-m3` (1.2 GB) on the server; tested with a simulated one |
| Learns | Working as memory | Preferences, facts and corrections are stored and used. **The language model does not retrain itself** |
| Organization, site, network, group, device, interface, address, VLAN, connection | Working | Groups can contain groups |
| Provenance: given, read, from a document, by the model, verified, unknown | Working | |
| Reasoning about faults | Working by rules, simulated devices | The model may explain the findings; an explanation with an address, device or VLAN that is not in them is thrown away |
| Several AI models, order, fallback, local or external | Working | Settings, AI models. An external service gets nothing that contains your records. **No feature sends a question to it automatically yet**, so it is prepared, not used |
| Benchmark | Working | 38 cases: English, Roman Urdu, Urdu, entities, planning, asking, follow-up, long context, tools. No result with a real model yet |
| Voice | Partial | Recording, upload, decoding and the way into the agent work. Recognition of real speech is not tested |
| Documents: PDF, Word, text, CSV, Excel | Working | Scans and pictures are not read |
| Agent as the first screen; update button | Working | |
| Server update from the program | Working | Tested on a complete installation: 1.5.0 to a test version, 52 s, about 9 s unavailable, backup made and compared before |
| Alerts only inside the program | Working | No Telegram, e-mail or other service |
| Devices are only read | Working | There is no code that changes a device |
| Two-factor sign-in, list of sessions | Working | Optional, or required by the administrator. See above |
| Roles Owner and Delegate | **Missing** | Present: administrator, engineer, operator, viewer, client accounts |
| Stored passwords can only be replaced, not viewed | Working | Since 1.6.0 |
| ONU and ONT records; other than standard values of VSOL | **Missing** | |
| Approved changes on devices | **Missing** on purpose | Needs its own design and approval |

## 4. Upgrade and rollback

Upgrade from 1.4.0, keeps all data (migration `0007` adds two tables and some columns):

```bash
cd ~ && git clone --branch v1.8.1 https://github.com/ihtishamshahzad7/Uplinko-Agent uplinko-1.8.1
cd uplinko-1.8.1 && sudo bash scripts/upgrade.sh
sudo uplinko-agent models        # AI, search and speech models, about 7 GB, only what is missing
```

From then on: **Settings, Server version, Look for a new version, Update** in the program.

Back to the version before, with today's records. A backup is made and compared first. Groups, plans and the search index are removed, because the older version cannot store them:

```bash
sudo uplinko-agent rollback
```

Tested: 1.4.0 from GitHub, upgrade, use, rollback to 1.4.0; devices, notes and tasks were still there.

The Windows program: open an older installer after uninstalling the newer one. The address of the server is asked again.

## 5. Test the real models on your server

```bash
sudo uplinko-agent benchmark                                  # as the program uses them
sudo docker exec uplinko-agent-ollama-1 ollama pull qwen3:14b
sudo uplinko-agent benchmark --choose      # compare, and use the best
sudo uplinko-agent test-voice recording.m4a                   # your own voice
```

It prints right or wrong for every case and the time. It uses invented records and changes nothing.
