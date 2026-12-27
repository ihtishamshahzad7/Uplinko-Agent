import { expect, test } from "vitest";
import { parseWireguard } from "../wg";

const PRIVATE = "cHJpdmF0ZXByaXZhdGVwcml2YXRlcHJpdmF0ZTEyMzQ=", PSK = "cHNrcHNrcHNrcHNrcHNrcHNrcHNrcHNrcHNrcHNrMTI=";
const conf = `[Interface]\r\nPrivateKey = ${PRIVATE}\r\nAddress = 10.99.0.2/24\r\nListenPort = 13231\r\n\r\n[Peer] # server\r\nPublicKey = c2VydmVyc2VydmVyc2VydmVyc2VydmVyc2VydmVyMTI=\r\nPresharedKey=${PSK}\r\nEndpoint = vpn.example.net:51820\r\nAllowedIPs = 10.99.0.0/24, 10.10.0.0/16\r\nPersistentKeepalive = 25\r\n`;

test("keeps public metadata and drops every secret", () => {
  const m = parseWireguard(conf, "wazirabad.conf");
  expect(m).toMatchObject({ interfaceName: "wazirabad", address: "10.99.0.2/24", listenPort: 13231, removedSecrets: 2 });
  expect(m.peers[0]).toEqual({ publicKey: "c2VydmVyc2VydmVyc2VydmVyc2VydmVyc2VydmVyMTI=", endpoint: "vpn.example.net:51820", allowedIps: ["10.99.0.0/24", "10.10.0.0/16"], keepalive: 25 });
  expect(JSON.stringify(m)).not.toContain(PRIVATE);
  expect(JSON.stringify(m)).not.toContain(PSK);
});

test("rejects other files", () => expect(() => parseWireguard("hello")).toThrow());
