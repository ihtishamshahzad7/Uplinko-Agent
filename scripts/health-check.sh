#!/usr/bin/env bash
# Prints the state of every part. Exit code 1 if a required part is not working.
set -uo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
bad=0
fail() { printf '    FAIL %s\n' "$*"; bad=1; }
services=(db api ai worker web ollama); [[ -z $(setting SYSLOG_PORT) ]] || services+=(syslog)
for s in "${services[@]}"; do
  id=$(compose ps -q "$s" 2>/dev/null)
  st=$([[ -n $id ]] && docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" || echo "not running")
  case $st in healthy|running) ok "$s" ;; starting) warn "$s is still starting" ;; *) if [[ $s == ollama ]]; then warn "ollama: $st"; else fail "$s: $st"; fi ;; esac
done
port=$(setting HTTPS_PORT); bind=$(setting BIND_ADDRESS); [[ -n $bind && $bind != 0.0.0.0 ]] || bind=127.0.0.1
if curl -fsS --noproxy '*' --cacert "$ETC_DIR/certs/server.crt" --connect-to "::$bind:${port:-443}" --max-time 10 \
    "https://$(openssl x509 -in "$ETC_DIR/certs/server.crt" -noout -subject -nameopt multiline | sed -n 's/ *commonName *= //p'):${port:-443}/api/health" >/dev/null; then ok "HTTPS and API"
else fail "HTTPS or API not answering"; fi
cpu_ok || cpu_advice
installed=$(compose exec -T ollama ollama list </dev/null 2>/dev/null | awk 'NR > 1 {print $1}')
for k in OLLAMA_FAST_MODEL OLLAMA_MODEL; do
  m=$(setting $k); [[ -n $m && $m != off ]] || continue
  [[ $k == OLLAMA_MODEL ]] && what="planning and questions" || what="conversation"
  if grep -qxF "$m" <<<"$installed"; then ok "AI model $m, for $what"; else warn "AI model $m, for $what, is not installed (sudo uplinko-agent models)"; fi
done
compose exec -T ollama ollama ps </dev/null 2>/dev/null | awk 'NR > 1 {print "         in memory: " $1 ", " $3 " " $4}'
id=$(compose ps -q ollama 2>/dev/null)
[[ -z $id ]] || echo "         AI limits: $(docker stats --no-stream --format '{{.MemUsage}}' "$id"), $(setting AI_CPUS) processors, $(setting OLLAMA_NUM_THREAD) threads"
if compose exec -T api python -c 'import sys; from app.voice_engine.engine import installed; sys.exit(not installed())' 2>/dev/null; then ok "Speech model"; else warn "Speech model is not installed (sudo uplinko-agent models)"; fi
if systemctl is-active --quiet uplinko-wg-status.timer; then ok "WireGuard status reader"; else warn "WireGuard status reader is not active"; fi
if systemctl is-active --quiet uplinko-control.path; then ok "Backup from the web page"; else warn "uplinko-control.path is not active; backups cannot be started from the web page"; fi
end=$(openssl x509 -in "$ETC_DIR/certs/server.crt" -noout -enddate | cut -d= -f2)
if openssl x509 -in "$ETC_DIR/certs/server.crt" -noout -checkend 1209600 >/dev/null; then ok "Certificate valid until $end"; else warn "Certificate ends on $end"; fi
last=$(find "$BACKUP_DIR" -name 'uplinko-*.tar.gpg' -mtime -2 2>/dev/null | head -n1)
if [[ -n $last ]]; then ok "Backup from the last two days"; else warn "No backup in the last two days"; fi
use=$(df --output=pcent /var/lib | tail -n1 | tr -dc 0-9); if ((use < 90)); then ok "Disk ${use}% used"; else fail "Disk ${use}% used"; fi
exit $bad
