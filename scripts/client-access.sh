#!/usr/bin/env bash
# Shows everything that the Windows program "Uplinko Agent Client" needs, and checks that this server is ready for it.
# It reads the existing configuration and changes nothing, except one firewall rule if --allow-from is given. Safe to run again.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
MIN=1.3.0 allow=""
while (($#)); do case $1 in
  --allow-from) allow=${2:?Give a network, such as 192.0.2.0/24}; shift 2 ;;
  -h|--help) echo "sudo uplinko-agent client-access [--allow-from NETWORK]   e.g. --allow-from 192.0.2.0/24"; exit 0 ;;
  *) die "Unknown option $1" ;;
esac; done
need_root; need_install
bad=0
fail() { printf '    FAIL %s\n' "$*"; bad=1; }
crt=$ETC_DIR/certs/server.crt
[[ -f $crt ]] || die "The certificate $crt is missing. Run install.sh again."
port=$(setting HTTPS_PORT); port=${port:-443}
bind=$(setting BIND_ADDRESS); [[ -n $bind && $bind != 0.0.0.0 ]] || bind=127.0.0.1
name=$(openssl x509 -in "$crt" -noout -subject -nameopt multiline | sed -n 's/ *commonName *= //p')

say "Checking this server"
finger() { openssl x509 -noout -fingerprint -sha256 | cut -d= -f2; }
pin=$(finger < "$crt")
served=$(timeout 10 openssl s_client -connect "$bind:$port" -servername "$name" </dev/null 2>/dev/null | finger 2>/dev/null || true)
if [[ -z $served ]]; then fail "Nothing answers on port $port. Look at: sudo uplinko-agent status"
elif [[ $served != "$pin" ]]; then fail "Port $port shows a different certificate than $crt. Run: sudo uplinko-agent restart"
else ok "Port $port answers with the expected certificate"; fi
health=$(curl -fsS --noproxy '*' --cacert "$crt" --connect-to "::$bind:$port" --max-time 10 "https://$name:$port/api/health" 2>/dev/null || true)
version=$(sed -n 's/.*"version": *"\([0-9.]*\)".*/\1/p' <<<"$health")
if [[ -z $version ]]; then fail "The API does not answer. Look at: sudo uplinko-agent status"
elif [[ $(printf '%s\n' "$MIN" "$version" | sort -V | head -n1) != "$MIN" ]]; then fail "This server runs $version. The Windows program needs $MIN or newer: get the new version and run  sudo bash scripts/upgrade.sh"
else ok "The API answers, version $version"; fi
if openssl x509 -in "$crt" -noout -checkend 1209600 >/dev/null; then ok "Certificate valid until $(openssl x509 -in "$crt" -noout -enddate | cut -d= -f2)"
else warn "The certificate ends within 14 days. After a new one, every user has to confirm the new fingerprint."; fi
db=$(ss -Hlnt "sport = :5432" 2>/dev/null | grep -vE '127\.0\.0\.1|\[::1\]' || true)
if [[ -z $db ]]; then ok "The database is not reachable from outside"; else warn "Something listens on port 5432 for other computers. Uplinko Agent does not need that."; fi

if [[ -n $allow ]]; then
  python3 -c 'import ipaddress,sys; ipaddress.ip_network(sys.argv[1])' "$allow" 2>/dev/null || die "'$allow' is not a network. Example: 192.0.2.0/24"
  if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
    ufw allow proto tcp from "$allow" to any port "$port" >/dev/null; ok "Firewall: $allow may reach port $port"
  else warn "UFW is not active, so no rule was added. Allow TCP port $port from $allow in your own firewall."; fi
fi

((bad == 0)) || { printf '\nNot ready. Fix the lines marked FAIL, then run this again.\n'; exit 1; }
suffix=""; [[ $port == 443 ]] || suffix=":$port"
say "Give this to the users of the Windows program"
echo "    Server address   https://$name$suffix"
if [[ -f $ETC_DIR/certs/.custom ]]; then echo "    Certificate      from a public authority, so Windows trusts it by itself"
else
  echo "    Fingerprint      $pin"
  echo "    The program shows the same fingerprint at the first connection. Send it over a different way than the address, such as by phone."
fi
echo "    Sign-in          the username and password of the client account (web page, Client accounts)"
