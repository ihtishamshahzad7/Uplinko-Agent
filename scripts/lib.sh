# shellcheck shell=bash disable=SC2034
# Shared settings and helpers. Sourced by the other scripts.
APP_DIR=/opt/uplinko-agent
ETC_DIR=/etc/uplinko-agent
ENV_FILE=$ETC_DIR/uplinko.env
BACKUP_DIR=/var/backups/uplinko-agent
STATE_DIR=/var/lib/uplinko-agent
BACKUP_KEY=$ETC_DIR/backup.key
export UPLINKO_ENV_FILE=$ENV_FILE

say()  { printf '\n==> %s\n' "$*"; }
ok()   { printf '    ok   %s\n' "$*"; }
warn() { printf '    WARN %s\n' "$*" >&2; }
die()  { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
need_root() { [[ $EUID -eq 0 ]] || die "Run this with sudo."; }
need_install() { [[ -f $ENV_FILE && -d $APP_DIR ]] || die "Uplinko Agent is not installed here. Run install.sh first."; }
compose() {
  local files=(-f "$APP_DIR/docker-compose.yml")
  [[ -z $(setting HTTP_PORT) ]] || files+=(-f "$APP_DIR/deployment/docker/http-port.yml")
  [[ -z $(setting SYSLOG_PORT) ]] || files+=(-f "$APP_DIR/deployment/docker/syslog.yml")
  docker compose --project-directory "$APP_DIR" --env-file "$ENV_FILE" "${files[@]}" "$@"
}
# Reads one setting without executing the file.
setting() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n1; }
set_setting() {
  local tmp; tmp=$(mktemp "$ETC_DIR/.env.XXXXXX")
  grep -v "^$1=" "$ENV_FILE" > "$tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$tmp"
  chmod 600 "$tmp"; mv "$tmp" "$ENV_FILE"
}
confirm() { # confirm "text" WORD
  local a; printf '%s\nType %s to continue: ' "$1" "$2"; read -r a; [[ $a == "$2" ]]
}
wait_healthy() { # wait_healthy service seconds
  local id s i
  for ((i = 0; i < $2; i += 3)); do
    id=$(compose ps -q "$1" 2>/dev/null || true)
    if [[ -n $id ]]; then
      s=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id")
      [[ $s == healthy || $s == running ]] && return 0
    fi
    sleep 3
  done
  return 1
}
