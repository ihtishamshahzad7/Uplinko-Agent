#!/usr/bin/env bash
# Optional: gives this server its own WireGuard interface (uplinko0) for reaching remote sites.
# It never touches other WireGuard interfaces, and the private key never leaves /etc/wireguard.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
IF=uplinko0 CONF=/etc/wireguard/uplinko0.conf KEY=/etc/wireguard/uplinko0.key
usage() {
  cat <<'T'
sudo uplinko-agent wireguard init --address 10.99.0.1/24 [--port 51820] [--allow-web]
    Create the interface. Sites cannot open connections to this server or to each other;
    --allow-web lets them open the web page (port 443).
sudo uplinko-agent wireguard add-peer NAME PUBLIC_KEY ALLOWED_IPS
    ALLOWED_IPS example: 10.99.0.2/32,10.10.0.0/24
sudo uplinko-agent wireguard show
T
}
need_root
cmd=${1:-help}; shift || true
case $cmd in
init)
  addr="" port=51820 web=0
  while (($#)); do case $1 in --address) addr=${2:?}; shift 2 ;; --port) port=${2:?}; shift 2 ;; --allow-web) web=1; shift ;; *) usage; exit 2 ;; esac; done
  [[ $addr =~ ^[0-9.]+/[0-9]+$ && $port =~ ^[0-9]+$ ]] || { usage; die "Give --address such as 10.99.0.1/24"; }
  [[ ! -e $CONF ]] || die "$CONF already exists. Nothing was changed."
  command -v wg-quick >/dev/null || { apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq wireguard iptables; }
  umask 077
  wg genkey > "$KEY"
  {
    echo "# Managed by Uplinko Agent (scripts/wireguard.sh)"
    echo "[Interface]"
    echo "Address = $addr"
    echo "ListenPort = $port"
    echo "PostUp = wg set %i private-key $KEY"
    # The mangle table is checked before Docker's own rules, so this also covers published container ports.
    echo "PostUp = iptables -t mangle -I PREROUTING -i %i -m conntrack --ctstate NEW -j DROP"
    echo "PostDown = iptables -t mangle -D PREROUTING -i %i -m conntrack --ctstate NEW -j DROP"
    if ((web)); then
      echo "PostUp = iptables -t mangle -I PREROUTING -i %i -p tcp --dport 443 -j ACCEPT"
      echo "PostDown = iptables -t mangle -D PREROUTING -i %i -p tcp --dport 443 -j ACCEPT"
    fi
  } > "$CONF"
  systemctl enable --now "wg-quick@$IF"
  if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then ufw allow "$port/udp"; fi
  echo "Interface $IF is up. Server public key: $(wg show "$IF" public-key)"
  echo "UDP port $port must reach this server from the sites."
  ;;
add-peer)
  name=${1:-} pub=${2:-} ips=${3:-}
  [[ $name =~ ^[A-Za-z0-9._\ -]{1,60}$ && $pub =~ ^[A-Za-z0-9+/]{43}=$ && $ips =~ ^[0-9./,]+$ ]] || { usage; die "Check the name, public key and AllowedIPs"; }
  [[ -e $CONF ]] || die "Run init first"
  python3 - "$ips" "$pub" <<'PY' || die "Nothing was changed"
import ipaddress as ip, json, subprocess, sys
new, pub = [ip.ip_network(x) for x in sys.argv[1].split(",")], sys.argv[2]
bad = []
for n in new:
    if n.prefixlen < 8:
        bad.append(f"{n} is too large")
for line in subprocess.check_output(["wg", "show", "uplinko0", "allowed-ips"], text=True).splitlines():
    key, *nets = line.split()
    if key == pub:
        bad.append("this public key is already a peer")
    bad += [f"{n} overlaps {o} of another peer" for o in nets if o != "(none)" for n in new if ip.ip_network(o).overlaps(n)]
for r in json.loads(subprocess.check_output(["ip", "-j", "-4", "route"])):
    if r["dst"] != "default" and r.get("dev") != "uplinko0":
        bad += [f"{n} overlaps the server's own route {r['dst']} on {r.get('dev')}" for n in new if ip.ip_network(r["dst"]).overlaps(n)]
if bad:
    sys.exit("Refused: " + "; ".join(bad))
PY
  cp -p "$CONF" "$CONF.bak"
  printf '\n[Peer]\n# %s\nPublicKey = %s\nAllowedIPs = %s\n' "$name" "$pub" "$ips" >> "$CONF"
  wg set "$IF" peer "$pub" allowed-ips "$ips"
  for n in ${ips//,/ }; do ip route replace "$n" dev "$IF"; done
  srv=$(wg show "$IF" public-key); port=$(wg show "$IF" listen-port); net=$(ip -4 -o addr show "$IF" | awk '{print $4; exit}')
  cat <<T
Peer $name added. On the site's MikroTik (RouterOS 7), check and run:

/interface/wireguard/peers/add interface=YOUR-WG-INTERFACE public-key="$srv" endpoint-address=THIS-SERVER-PUBLIC-IP endpoint-port=$port allowed-address=${net%/*}/32 persistent-keepalive=25s
/ip/firewall/filter/add chain=input action=accept src-address=${net%/*} in-interface=YOUR-WG-INTERFACE protocol=tcp dst-port=8729 comment="Uplinko Agent" place-before=0

Then add the site and peer in the web page under WireGuard.
T
  ;;
show) wg show "$IF" ;;
*) usage ;;
esac
