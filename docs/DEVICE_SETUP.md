# Read-only access on devices

Replace `SERVER-IP` with the address the device sees: the server's LAN address, or its tunnel address (such as 10.99.0.1) for remote sites. Always create a separate read-only account.

## MikroTik (RouterOS 7)

```routeros
/user/group/add name=uplinko-ro policy=read,api,test
/user/add name=uplinko group=uplinko-ro password="A-LONG-RANDOM-PASSWORD" address=SERVER-IP/32

/certificate/add name=uplinko-api common-name=uplinko-api days-valid=3650 key-usage=tls-server
/certificate/sign uplinko-api
/ip/service/set api-ssl certificate=uplinko-api address=SERVER-IP/32 disabled=no

/ip/firewall/filter/add chain=input action=accept protocol=tcp dst-port=8729 src-address=SERVER-IP comment="Uplinko Agent" place-before=0
```

In Uplinko Agent choose **RouterOS API over TLS**. `test` is only needed for the LAN test (ping from the router); leave it out if you do not use that. On RouterOS 6 use spaces instead of slashes (`/user group add ...`).

The unencrypted API (8728) sends the password in clear text. Use it only inside a tunnel.

What is read: identity, resources, interfaces, VLANs, bridge VLANs, addresses, neighbours, and static, connected and default routes. Dynamic interfaces such as PPPoE sessions and the BGP table are never requested, so a BNG or border router is not loaded.

## Cisco IOS and IOS XE

```text
username uplinko privilege 1 secret A-LONG-RANDOM-PASSWORD
ip access-list standard UPLINKO
 permit host SERVER-IP
! Apply the list to your VTY lines only if it also contains your other management addresses.
```

NX-OS: `username uplinko password A-LONG-RANDOM-PASSWORD role network-operator`

Only `show` commands are sent. LLDP or CDP should be enabled so that links between devices can be confirmed.

**Older switches:** SSH software that offers only SHA-1 algorithms is refused, because it is no longer safe. Update the IOS version, or read the switch with SNMPv3:

```text
snmp-server group UPLINKO v3 priv
snmp-server user uplinko UPLINKO v3 auth sha-2 256 AUTH-PASSWORD priv aes 128 PRIVACY-PASSWORD
```

If the IOS version offers only `auth sha`, choose SHA-1 for this device in the web page. If it offers no SNMPv3 at all, use SNMP v2c inside a tunnel. Telnet is the last resort; see [PROTOCOLS.md](PROTOCOLS.md).

## MikroTik over SNMPv3 or SSH

Only if the API cannot be used. RouterOS offers SHA-1 with AES for SNMPv3, so choose **SHA-1** and **AES-128** in the web page. The user name is the name of the community.

```routeros
/snmp/community/add name=uplinko security=private read-access=yes write-access=no addresses=SERVER-IP/32 authentication-protocol=SHA1 authentication-password="AUTH-PASSWORD" encryption-protocol=AES encryption-password="PRIVACY-PASSWORD"
/snmp/set enabled=yes
```

For SSH, the account needs the policy `read,ssh`.

## Huawei VRP

Create a user with SSH service at level 1 (monitoring). Only `display` commands are sent.

## SNMP (OLTs and other vendors)

Choose **SNMPv3** with authentication and encryption where the device supports it, otherwise **SNMP v2c** with a read-only community inside a management network or tunnel. SNMP v1 is for devices that know nothing else. Limit SNMP to SERVER-IP on the device. For a Huawei OLT, SNMP also gives the number of ONTs in total and online.

## Sending logs to the server

Turn on log collection first (`--syslog-port 514`).

```routeros
/system/logging/action/add name=uplinko target=remote remote=SERVER-IP remote-port=514
/system/logging/add topics=info action=uplinko
/system/logging/add topics=warning action=uplinko
/system/logging/add topics=error action=uplinko
/system/logging/add topics=critical action=uplinko
```

Cisco IOS: `logging host SERVER-IP` and `logging trap notifications`. Huawei VRP: `info-center loghost SERVER-IP`.

The sender address must be the device's management address, or another address that was read from this device.

## WireGuard for remote sites

If this server already reaches the sites (through an existing VPN or router), nothing is needed here; enter the site and peers in the web page for documentation and status.

To give the server its own tunnel interface:

```bash
sudo uplinko-agent wireguard init --address 10.99.0.1/24
sudo uplinko-agent wireguard add-peer "Wazirabad CCR" PEER_PUBLIC_KEY 10.99.0.2/32,10.10.0.0/24
```

On the site's MikroTik, create the interface first and use its public key above:

```routeros
/interface/wireguard/add name=wg-uplinko listen-port=13231
/ip/address/add address=10.99.0.2/24 interface=wg-uplinko
/interface/wireguard/print
```

`add-peer` then prints the matching peer command for the MikroTik. Existing WireGuard interfaces are never changed. Sites cannot open connections to the server or to each other.

Two sites with the same LAN range cannot both be routed on one interface; `add-peer` refuses the second one. Use a unique management range per site, or netmap the LAN on the site's router.
