import { expect, test } from "vitest";
import { hasKey, isWireguard, refusal, stripSecrets } from "../files";

const K = "A".repeat(43) + "=";
test("secrets are taken out of configurations before they are sent", () => {
  const ros = `/interface wireguard\nadd listen-port=13231 name=wg1 private-key="${K}"\n/ppp secret\nadd name=user1 password=Hunter22 service=pppoe\n/snmp community\nset [ find default=yes ] name=comm99\n/system identity\nset name=CCR-1\n/radius\nadd address=10.0.0.9 secret="two words"`;
  const r = stripSecrets(ros);
  for (const x of [K, "Hunter22", "comm99", "two words"]) expect(r.text).not.toContain(x);
  for (const x of ["name=wg1", "name=user1", "name=CCR-1", "address=10.0.0.9", "service=pppoe"]) expect(r.text).toContain(x);
  expect(r.removed).toBe(4);
  const ios = `hostname SW\nenable secret 5 $1$ab$cd\nusername admin privilege 15 secret 9 $9$xyz\nsnmp-server community verysecret RO\nsnmp-server user u g v3 auth sha AuthPw123 priv aes 128 PrivPw123\nline vty 0 4\n password 7 0822455D0A16\ninterface Vlan10\n description secret room`;
  const i = stripSecrets(ios).text;
  for (const x of ["$1$ab$cd", "$9$xyz", "verysecret", "AuthPw123", "0822455D0A16"]) expect(i).not.toContain(x);
  expect(i).toContain("description secret room");
  expect(stripSecrets(`[Interface]\nPrivateKey = ${K}\nAddress = 10.0.0.1/24`).text).toBe("[Interface]\nPrivateKey = [removed]\nAddress = 10.0.0.1/24");
  expect(stripSecrets("local-user admin password irreversible-cipher $1a$abc").text).not.toContain("$1a$abc");
});

test("files are checked before they leave the computer", async () => {
  expect(await refusal(new File([`PrivateKey = ${K}`], "wg.conf"))).toContain("private key");
  expect(await refusal(new File([`add private-key="${K}"`], "x.rsc"))).toContain("private key");
  expect(await refusal(new File(["x"], "a.exe"))).toContain("not accepted");
  expect(await refusal(new File([], "a.txt"))).toContain("empty");
  expect(await refusal(new File([new Uint8Array(10 * 1024 * 1024 + 1)], "a.pdf"))).toContain("10 MB");
  expect(await refusal(new File(["plan"], "a.txt"))).toBe("");
  expect(isWireguard(`[Interface]\nAddress = 10.0.0.1/24`)).toBe(true);
  expect(isWireguard("interface Vlan10")).toBe(false);
  expect(hasKey("-----BEGIN RSA PRIVATE KEY-----")).toBe(true);
});
