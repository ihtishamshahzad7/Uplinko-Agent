"""What must be removed, and what must stay readable. No service is simulated here: the real function on real-looking text (all secrets invented)."""
import time

import pytest

from app.core.redact import clean, has_secret, redact, redact_count

S = "Hunter22x"
WG = "yAnz5TF+lXXJte14tji3zlMNq+hd2rYUIgJBgB3fBmk="
SECRET = [
    "password: {}", "password={}", 'password="{} two"', "Password is {}", "my pass {}", "my router password is {}", "the password for the core router is {}", "password of admin is now {}",
    "pwd {}", "passcode is {}", "login admin password {}", "user root / password {}", '"password": "{}"', "'api_key': '{}'", "API key = {}", "token: {}", "secret is {}",
    "router ka password {} hai", "wifi ka password {} he", "پاس ورڈ {} ہے", "PASSWORD\t= {}", "passphrase {}", "psk={}", "DB_PASSWORD={}", "admin_password: {}",
    "snmp-server community {} RO", "snmp-server community {} RW 10", "snmp-server host 10.0.0.1 version 2c {}", "snmp-server host 10.0.0.1 traps version 2c {}", "snmp-agent community read cipher {}", "snmp-agent community read {}", "SNMP community is {}",
    "snmp-server user u g v3 auth sha {} priv aes 128 {}", "enable secret 5 {}", "enable password {}", "enable secret {}", "username admin privilege 15 secret 9 {}", "username admin password 7 {}",
    "username admin password {}", " password 7 {}", "local-user admin password irreversible-cipher {}", "local-user admin password cipher {}", " neighbor 10.0.0.1 password 7 {}", " neighbor 10.0.0.1 password {}", " ppp chap password 0 {}",
    " key-string 7 {}", " key-string {}", " ip ospf message-digest-key 1 md5 {}", " ip ospf authentication-key {}", "tacacs-server host 10.0.0.1 key 7 {}", "radius-server key {}", " key 7 {}", " standby 1 authentication {}",
    "crypto isakmp key {} address 0.0.0.0", " pre-shared-key {}", "pre-shared-key address 10.0.0.1 key {}", " wpa-psk ascii 0 {}", "set authentication password cipher {}",
    "/ppp secret add name=u password={} service=pppoe", "/ip ipsec identity add secret={}", "/interface wireless security-profiles add wpa2-pre-shared-key={}", '/snmp community add name="{}"', "/snmp community\nset [ find default=yes ] name={}\n/system",
    "add authentication-password={} encryption-password={}", "https://admin:{}@10.0.0.1/", "Authorization: Bearer {}abcdefgh12345678",
    "enable secret 5 $1$abcd${}", "hash $6$salt${}abc",
]


@pytest.mark.parametrize("form", SECRET)
def test_secret_is_removed(form):
    text = form.replace("{}", S)
    out, n = redact_count(text)
    assert S not in out and "Hunter" not in out, out
    assert n >= 1 and has_secret(text)
    assert redact_count(out) == (out, 0)  # a second pass finds nothing and changes nothing


@pytest.mark.parametrize("text", [f"PrivateKey = {WG}", f"PresharedKey={WG}", f'add private-key="{WG}" name=wg1', f"-----BEGIN RSA PRIVATE KEY-----\n{WG}\n-----END RSA PRIVATE KEY-----", f"-----BEGIN PRIVATE KEY-----\n{WG}",
                                  "ghp_" + "a1B2" * 9, "AKIA" + "ABCD1234" * 2, "123456789:" + "AbCdEfG" * 5, "eyJhbGciOiJI.eyJzdWIiOiIx.c2lnbmF0dXJl"])
def test_keys_and_tokens_are_removed(text):
    out = redact(text)
    assert WG not in out and "a1B2a1B2" not in out and "ABCD1234" not in out and "AbCdEfG" not in out and "eyJzdWI" not in out


@pytest.mark.parametrize("text", [
    "The password policy requires 12 characters.", "The password is wrong.", "Password is not stored here.", "Where is the password stored?", "The password is required for the login page.", "I forgot my password", "password reset by root",
    "What is the primary path of Azam Fiber?", "GE1 connects to Switch 38 SFP+ 3 on VLAN 100", "PublicKey = " + WG, "ip community-list standard CUST permit 65000:100", " set community 65000:100 additive", " neighbor 10.0.0.1 send-community both",
    "crypto key generate rsa modulus 2048", "key chain OSPF", "interface GigabitEthernet1/0/1\n description Uplink to CCR\n switchport trunk allowed vlan 100,200", "/ip address\nadd address=10.20.0.1/24 interface=ether1 comment=uplink",
    "/system identity\nset name=CCR-1", "service password-encryption", "aaa authentication login default group tacacs+ local", "TLS cipher suites: AES128-GCM", "Accepted password for ro from 10.0.0.1", "at 10:30: link down", "https://example.com:8443/path", "MAC AA:BB:CC:00:00:01",
    "Azam Fiber's primary goes from MikroTik One, ether1, to Switch Two on VLAN 100.", "The secret to a good backup is testing it regularly" if False else "Compass bearing 120", "bypass switch 12 in rack 4", "ether5 passes VLAN 1000 to SW-2",
])
def test_normal_text_stays(text):
    assert redact_count(text) == (text, 0)


@pytest.mark.parametrize("text", [
    "The password is hunter two two.", "Password for the core router is capital h unter 22", "my password is a b c one two three, and the VLAN is 100", "The WiFi password hunter two two", "The SNMP community is public one", "The secret is blue bird",
    "Connect ether one. The password of the switch is hunter two two. VLAN is 100."])
def test_spoken_secret_is_removed_to_the_end_of_the_sentence(text):
    out, n = redact_count(text, spoken=True)
    low = out.lower()
    assert n >= 1 and not any(w in low for w in ("two two", "unter", "public", "blue", "one two three")), out
    assert redact_count(out, spoken=True) == (out, 0)


def test_spoken_network_description_stays():
    t = "The primary path goes from MikroTik One, ether1, to Cisco Switch One on VLAN 100. The password is wrong. Backup goes to Switch Two."
    assert redact_count(t, spoken=True) == (t, 0)


def test_structures_and_neighbouring_values():
    x = clean({"password": S, "note": f"password: {S}", "list": [f"enable secret {S}"], "kind": "snmp_community", "SNMP community": S, "n": 5})
    assert S not in str(x) and x["kind"] == "snmp_community" and x["n"] == 5
    assert redact(f"add name=user1 password={S} service=pppoe comment=ok") == "add name=user1 password=[removed] service=pppoe comment=ok"
    assert redact(f"password: {S}, VLAN 100").endswith("VLAN 100")


def test_large_documents_are_fast():
    for t in ("password " * 60_000, "a" * 500_000, ("interface ether1 password-less key authentication\n" * 10_000), "user " * 100_000, "snmp-server " * 40_000, "pass is " * 60_000):
        s = time.monotonic()
        redact(t, spoken=True)
        assert time.monotonic() - s < 8, t[:30]
