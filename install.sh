#!/usr/bin/env bash
# Uplinko Agent installer for Ubuntu Server 24.04 LTS. Designed by DadaDevourer.
# Safe to run again: it keeps the existing database, secrets, certificate and settings.
set -euo pipefail
SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=scripts/lib.sh
source "$SRC/scripts/lib.sh"

HOST="" DOMAIN="" EMAIL="" HTTP_PORT="" HTTPS_PORT="" BIND="" SYSLOG_PORT="" SKIP_MODELS=0 FORCE_OS=0
usage() {
  cat <<'T'
Usage: sudo bash install.sh [options]
  --host NAME_OR_IP   name or address users open in the browser (default: this server's address)
  --domain NAME --email YOU@EXAMPLE.COM
                      get a trusted Let's Encrypt certificate (NAME must point to this server
                      and port 80 must be reachable from the internet)
  --port N            the one port of the application, default 443
  --bind ADDRESS      listen on one address of this server only (default: all)
  --http-port N       also open a port that redirects to HTTPS (off by default; "off" closes it again)
  --syslog-port N     receive log messages from known devices on this port, UDP and TCP, for example 514
                      (off by default; "off" closes it again)
  --skip-models       do not download the AI and speech models now
  --allow-other-os    continue on a system other than Ubuntu 24.04 (not tested)
T
}
while (($#)); do
  case $1 in
    --host) HOST=${2:?}; shift 2 ;;
    --domain) DOMAIN=${2:?}; HOST=$DOMAIN; shift 2 ;;
    --email) EMAIL=${2:?}; shift 2 ;;
    --http-port) HTTP_PORT=${2:?}; shift 2 ;;
    --syslog-port) SYSLOG_PORT=${2:?}; shift 2 ;;
    --bind) BIND=${2:?}; shift 2 ;;
    --port|--https-port) HTTPS_PORT=${2:?}; shift 2 ;;
    --skip-models) SKIP_MODELS=1; shift ;;
    --allow-other-os) FORCE_OS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage; die "Unknown option: $1" ;;
  esac
done
for p in "${HTTP_PORT/#off/}" "${SYSLOG_PORT/#off/}" "$HTTPS_PORT"; do [[ -z $p || $p =~ ^[0-9]{1,5}$ ]] || die "Port must be a number"; done
[[ -z $HOST || $HOST =~ ^[A-Za-z0-9.:-]+$ ]] || die "--host must be a host name or IP address"
[[ -z $BIND || $BIND =~ ^[0-9]+(\.[0-9]+){3}$ ]] || die "--bind must be an IPv4 address of this server"
[[ -z $DOMAIN || $DOMAIN =~ ^([A-Za-z0-9-]+\.)+[A-Za-z]{2,}$ ]] || die "--domain must be a full domain name"
[[ -z $DOMAIN || $EMAIL == *@*.* ]] || die "--domain also needs --email for expiry notices"
need_root
mkdir -p "$ETC_DIR" && chmod 700 "$ETC_DIR"
LOG=/var/log/uplinko-agent-install.log
touch "$LOG" && chmod 600 "$LOG"
trap 'echo; echo "Installation stopped at line $LINENO. Your data was not deleted. Details: $LOG. Run the installer again after fixing the cause." >&2' ERR

say "Checking the server"
# shellcheck disable=SC1091
. /etc/os-release
if [[ $ID != ubuntu || $VERSION_ID != 24.04 ]]; then
  ((FORCE_OS)) || die "This installer is for Ubuntu 24.04; found $PRETTY_NAME. Use --allow-other-os to try anyway."
  warn "Not tested on $PRETTY_NAME"
else ok "$PRETTY_NAME"; fi
[[ $(uname -m) == x86_64 ]] || warn "Only x86_64 was tested; found $(uname -m)"
CPUS=$(nproc); RAM=$(awk '/MemTotal/{printf "%d", $2/1048576 + 0.5}' /proc/meminfo); DISK=$(df --output=avail -BG /opt | tail -n1 | tr -dc 0-9)
echo "    $CPUS CPU cores, ${RAM} GB memory, ${DISK} GB free disk"
if ((RAM < 8)); then warn "Less than 8 GB memory: only the small AI model fits, so planning will be weaker."; fi
cpu_ok || cpu_advice
if [[ ! -d $APP_DIR ]] && ((DISK < 25)); then die "At least 25 GB of free disk space is needed."; fi

[[ -f $ENV_FILE ]] && OLD=1 || OLD=0
if ((OLD)); then HTTP_PORT=${HTTP_PORT:-$(setting HTTP_PORT)}; HTTPS_PORT=${HTTPS_PORT:-$(setting HTTPS_PORT)}; BIND=${BIND:-$(setting BIND_ADDRESS)}; SYSLOG_PORT=${SYSLOG_PORT:-$(setting SYSLOG_PORT)}; fi
HTTPS_PORT=${HTTPS_PORT:-443}; BIND=${BIND:-0.0.0.0}
[[ -z $DOMAIN ]] || HTTP_PORT=${HTTP_PORT:-80}
[[ $HTTP_PORT != off ]] || HTTP_PORT=""
[[ $SYSLOG_PORT != off ]] || SYSLOG_PORT=""
[[ -z $SYSLOG_PORT || $SYSLOG_PORT != "$HTTPS_PORT" && $SYSLOG_PORT != "$HTTP_PORT" ]] || die "The syslog port must differ from the web ports"
if [[ -n $SYSLOG_PORT && -z $(docker ps -q --filter label=com.docker.compose.project=uplinko-agent --filter label=com.docker.compose.service=syslog 2>/dev/null || true) && -n $(ss -Hlnu "sport = :$SYSLOG_PORT"; ss -Hlnt "sport = :$SYSLOG_PORT") ]]; then
  die "Port $SYSLOG_PORT is already used, probably by rsyslog. Choose another one with --syslog-port."
fi
[[ $BIND == 0.0.0.0 ]] || ip -4 -o addr show | grep -q " $BIND/" || die "$BIND is not an address of this server"
[[ $HTTP_PORT != "$HTTPS_PORT" ]] || die "The two ports must be different"
running_web=$(docker ps -q --filter label=com.docker.compose.project=uplinko-agent --filter label=com.docker.compose.service=web 2>/dev/null || true)
if [[ -z $running_web ]]; then
  for p in $HTTP_PORT $HTTPS_PORT; do
    if [[ -n $(ss -Hltn "sport = :$p") ]]; then die "Port $p is already used by another program. Choose another one with --port (or --http-port)."; fi
  done
fi
if [[ -n $DOMAIN && $HTTP_PORT != 80 ]]; then die "A Let's Encrypt certificate needs --http-port 80"; fi
ok "Application port $HTTPS_PORT on $BIND${HTTP_PORT:+, redirect from port $HTTP_PORT}${SYSLOG_PORT:+, device logs on port $SYSLOG_PORT}"

say "Installing system packages"
export DEBIAN_FRONTEND=noninteractive
pkgs=(ca-certificates curl openssl gnupg python3 iproute2)
command -v docker >/dev/null || pkgs+=(docker.io)
docker compose version >/dev/null 2>&1 || pkgs+=(docker-compose-v2)
docker buildx version >/dev/null 2>&1 || pkgs+=(docker-buildx)
missing=()
for p in "${pkgs[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
if ((${#missing[@]})); then apt-get update >>"$LOG" 2>&1; apt-get install -y "${missing[@]}" >>"$LOG" 2>&1; fi
if ! docker info >/dev/null 2>&1; then systemctl enable --now docker >>"$LOG" 2>&1; fi
docker info >/dev/null 2>&1 || die "Docker is installed but not running. Check: systemctl status docker"
ok "Docker $(docker version -f '{{.Server.Version}}')"

say "Copying the program to $APP_DIR"
if [[ $SRC != "$APP_DIR" ]]; then
  [[ -f $SRC/docker-compose.yml && -f $SRC/server/requirements.txt && -f $SRC/client/web/package-lock.json ]] || die "The source folder is incomplete. Clone or extract the whole repository."
  rm -rf "$APP_DIR".new.*
  new=$(mktemp -d "$APP_DIR.new.XXXX")
  tar -C "$SRC" --exclude=.git --exclude=node_modules --exclude=dist --exclude=__pycache__ --exclude='*.env' -cf - . | tar -C "$new" --no-same-owner -xf -
  # Files copied by hand from Windows can carry CRLF line endings, which break shell scripts.
  grep -rlZ $'\r$' --include='*.sh' --include='*.template' --include='*.yml' --include='*.service' --include='*.timer' --include='*.py' --include=uplinko-agent "$new" 2>/dev/null | xargs -0r sed -i 's/\r$//' || true
  chmod -R u=rwX,go=rX "$new"
  rm -rf "$APP_DIR.previous"
  if [[ -d $APP_DIR ]]; then mv "$APP_DIR" "$APP_DIR.previous"; fi
  mv "$new" "$APP_DIR"
fi
ok "Version $(cat "$APP_DIR/VERSION")"

say "Preparing settings"
IP=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' || true)
[[ $BIND == 0.0.0.0 ]] || IP=$BIND
[[ -n $IP ]] || IP=$(hostname -I | awk '{print $1}')
if ((!OLD)); then
  if [[ -n $(docker volume ls -q --filter name='^uplinko-agent_db$') ]]; then
    die "A database from an earlier installation exists, but $ENV_FILE is missing. Put that file back (it is inside every backup), or delete the old data with: docker volume rm uplinko-agent_db"
  fi
  voice=$((CPUS * 3 / 8)); ((voice >= 1)) || voice=1
  secret() { openssl rand -hex 24; }
  umask 077
  sed -e "s/^DB_OWNER_PASSWORD=.*/DB_OWNER_PASSWORD=$(secret)/" -e "s/^DB_APP_PASSWORD=.*/DB_APP_PASSWORD=$(secret)/" \
      -e "s#^CREDENTIAL_KEY=.*#CREDENTIAL_KEY=$(openssl rand -base64 32 | tr '+/' '-_')#" \
      -e "s/^WHISPER_THREADS=.*/WHISPER_THREADS=$voice/" \
      -e '1,2d' "$APP_DIR/.env.example" > "$ENV_FILE"
  umask 022
  ok "New secrets generated in $ENV_FILE"
else
  ok "Existing settings and secrets kept"
fi
set_setting HTTP_PORT "$HTTP_PORT"; set_setting HTTPS_PORT "$HTTPS_PORT"; set_setting BIND_ADDRESS "$BIND"
set_setting SYSLOG_PORT "$SYSLOG_PORT"; set_setting SYSLOG_ENABLED "$([[ -n $SYSLOG_PORT ]] && echo true || echo false)"
tune_ai
[[ -f $BACKUP_KEY ]] || (umask 077; openssl rand -base64 48 > "$BACKUP_KEY")
mkdir -p "$BACKUP_DIR" && chmod 700 "$BACKUP_DIR"
mkdir -p "$STATE_DIR/control" "$STATE_DIR/acme"
chown 10001:0 "$STATE_DIR/control" && chmod 750 "$STATE_DIR/control"   # 10001 is the user inside the application container
python3 "$APP_DIR/deployment/ubuntu/control.py" list

mkdir -p "$ETC_DIR/certs" && chmod 700 "$ETC_DIR/certs"
if [[ ! -f $ETC_DIR/certs/server.crt || -n $HOST && ! -f $ETC_DIR/certs/.custom ]]; then
  name=${HOST:-$IP}
  [[ $name =~ ^[0-9.]+$|: ]] && san="IP:$name" || san="DNS:$name"
  [[ $name == "$IP" ]] || san+=",IP:$IP"
  openssl req -x509 -newkey rsa:3072 -nodes -days 825 -subj "/CN=$name" -addext "subjectAltName=$san" \
    -keyout "$ETC_DIR/certs/server.key" -out "$ETC_DIR/certs/server.crt" 2>>"$LOG"
  chmod 600 "$ETC_DIR/certs/server.key"
  ok "Self-signed certificate for $name"
else ok "Existing certificate kept"; fi

say "Installing system services"
install -m 755 "$APP_DIR/deployment/ubuntu/uplinko-agent" /usr/local/bin/uplinko-agent
install -m 644 "$APP_DIR"/deployment/systemd/*.service "$APP_DIR"/deployment/systemd/*.timer "$APP_DIR"/deployment/systemd/*.path /etc/systemd/system/
printf 'd /run/uplinko-wg 0755 root root -\n' > /etc/tmpfiles.d/uplinko-agent.conf
mkdir -p /run/uplinko-wg

say "Building the application (several minutes the first time)"
compose build >>"$LOG" 2>&1 || { tail -n 25 "$LOG" >&2; die "The build failed. The full log is in $LOG"; }
ok "Images built"

say "Starting the database and applying migrations"
compose up -d db >>"$LOG" 2>&1
wait_healthy db 120 || die "The database did not start. See: sudo uplinko-agent logs db"
compose run --rm -T migrate >>"$LOG" 2>&1 || { tail -n 25 "$LOG" >&2; die "The database migration failed"; }
ok "Database ready"

say "Starting all services"
compose up -d --remove-orphans >>"$LOG" 2>&1
wait_healthy ai 120 || warn "The AI process did not start. Everything else works. See: sudo uplinko-agent logs ai"
wait_healthy api 180 || die "The application did not start. See: sudo uplinko-agent logs api"
systemctl daemon-reload
systemctl enable uplinko-agent.service >>"$LOG" 2>&1
systemctl enable --now uplinko-wg-status.timer uplinko-backup.timer uplinko-control.path >>"$LOG" 2>&1
ok "Services running and enabled at boot"
if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
  for p in $HTTPS_PORT $HTTP_PORT; do ufw allow "$p/tcp" >>"$LOG"; done; [[ -z $SYSLOG_PORT ]] || ufw allow "$SYSLOG_PORT" >>"$LOG"; ok "Firewall: port $HTTPS_PORT ${HTTP_PORT:+and $HTTP_PORT }allowed"
fi

command -v ufw >/dev/null && ufw status | grep -q '^Status: active' || echo "    Firewall: UFW is off. Allow only port $HTTPS_PORT${HTTP_PORT:+ and $HTTP_PORT} (and SSH) from your own networks; see SECURITY.md."

ADMIN_PW=""
if ! compose exec -T api python -m app.cli has-admin; then
  ADMIN_PW=$(openssl rand -base64 15 | tr '+/' 'xy')
  printf '%s\n' "$ADMIN_PW" | compose exec -T api python -m app.cli create-admin --username admin >>"$LOG"
fi

if [[ -n $DOMAIN ]]; then
  say "Getting a trusted certificate for $DOMAIN"
  command -v certbot >/dev/null || apt-get install -y certbot >>"$LOG" 2>&1
  wait_healthy web 60 || true
  mkdir -p /etc/letsencrypt/renewal-hooks/deploy
  printf '#!/bin/sh\n# Installs a renewed certificate.\nset -e\ncp -L "/etc/letsencrypt/live/%s/fullchain.pem" %s/certs/server.crt\ncp -L "/etc/letsencrypt/live/%s/privkey.pem" %s/certs/server.key\nchmod 600 %s/certs/server.key\ndocker exec uplinko-agent-web-1 nginx -s reload\n' \
    "$DOMAIN" "$ETC_DIR" "$DOMAIN" "$ETC_DIR" "$ETC_DIR" > /etc/letsencrypt/renewal-hooks/deploy/uplinko-agent
  chmod 755 /etc/letsencrypt/renewal-hooks/deploy/uplinko-agent
  if certbot certonly --webroot -w "$STATE_DIR/acme" -d "$DOMAIN" -m "$EMAIL" --agree-tos --non-interactive --keep-until-expiring >>"$LOG" 2>&1 \
     && /etc/letsencrypt/renewal-hooks/deploy/uplinko-agent; then touch "$ETC_DIR/certs/.custom"; ok "Certificate installed; it renews by itself"
  else warn "No certificate was issued, so the self-signed one stays. Check that $DOMAIN points here and port 80 is open, then run the installer again. Details: $LOG"; fi
fi

MODELS=ready
if ((SKIP_MODELS && OLD && TUNED)); then
  # This version uses other, faster models. They load in the background; until then the model that is installed answers.
  systemctl reset-failed uplinko-models.service >/dev/null 2>&1 || true
  if systemd-run --unit=uplinko-models --collect --setenv=HOME=/root bash "$APP_DIR/scripts/models.sh" >>"$LOG" 2>&1; then MODELS="the faster models are downloading in the background (about 5 GB); see: journalctl -u uplinko-models"
  else MODELS="not downloaded; run: sudo uplinko-agent models"; fi
elif ((SKIP_MODELS)); then MODELS="not downloaded; run: sudo uplinko-agent models"
else
  say "Downloading AI and speech models (about 6 GB)"
  bash "$APP_DIR/scripts/models.sh" || { MODELS="download failed; run again: sudo uplinko-agent models"; warn "Models could not be downloaded. Everything else works."; }
fi

say "Checking the result"
wait_healthy web 30 || true
HEALTH="is installed and running"
bash "$APP_DIR/scripts/health-check.sh" || HEALTH="is installed, but a part is NOT working (see FAIL above)"
trap - ERR
port=""; [[ $HTTPS_PORT == 443 ]] || port=":$HTTPS_PORT"
cat <<T

------------------------------------------------------------
Uplinko Agent $(cat "$APP_DIR/VERSION") $HEALTH.

  Open       https://${HOST:-$IP}$port
T
[[ -f $ETC_DIR/certs/.custom ]] || echo "             The browser warns about the self-signed certificate; that is expected."
[[ -z $ADMIN_PW ]] || cat <<T
  Username   admin
  Password   $ADMIN_PW   (temporary; shown only now)
T
cat <<T
  AI models  $MODELS

  Clients    sign in at the same address; create them under "Client accounts"
  Manage it  sudo uplinko-agent help
  Keep a copy of $BACKUP_KEY on another machine.
  Without it, encrypted backups cannot be restored.
------------------------------------------------------------
T
