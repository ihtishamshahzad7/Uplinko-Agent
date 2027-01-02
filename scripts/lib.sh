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
# Fits the AI settings to the processor and memory of this server. Prints what it changed. tune_ai force = also if it was done before.
tune_ai() {
  local cpus ram cores mem ai_cpus threads quick parallel=1 kv=f16 fast=qwen3:1.7b strong=qwen3:4b-instruct embed k v old changed=0
  [[ $(setting AI_TUNED) != off ]] || { ok "AI settings are kept (AI_TUNED=off)"; return 0; }
  [[ ${1:-} == force || $(setting AI_TUNED) != 1.8.0 ]] || return 0
  cpus=$(nproc); ram=$(awk '/MemTotal/{printf "%d", $2/1048576 + 0.5}' /proc/meminfo)
  cores=$(lscpu -p=Core,Socket 2>/dev/null | grep -v '^#' | sort -u | wc -l); ((cores >= 1)) || cores=$cpus
  ai_cpus=$((cpus - (cpus + 4) / 8)); ((ai_cpus >= 1)) || ai_cpus=1
  threads=$((cores < ai_cpus ? cores : ai_cpus))
  mem=$((ram - 3)); ((mem <= 16)) || mem=16; ((mem >= 3)) || mem=3
  ((ram >= 16)) || kv=q8_0
  embed=$(setting EMBEDDING_MODEL)
  if ((mem < 5)); then strong=$fast; fi
  if ((mem < 7)); then embed=off; fi
  old=$(setting OLLAMA_MODEL)
  # A model that somebody chose on purpose stays. The default of older versions does not: it is too slow without a graphics card.
  if [[ -n $old && $old != qwen3:8b && $old != qwen3:4b-instruct && $old != qwen3:1.7b ]]; then strong=$old; fi
  if [[ -n $(setting AI_TUNED) && ${1:-} != force ]]; then   # 1.7.0 or a comparison has chosen the models already
    strong=$old; fast=$(setting OLLAMA_FAST_MODEL)
  fi
  if [[ $fast == off || $fast == "$strong" ]]; then parallel=2; quick=$threads
  else   # each model has processors of its own, so a greeting does not wait while the other one plans
    quick=$((threads * 3 / 7)); ((quick >= 1)) || quick=1
    threads=$((threads - quick)); ((threads >= 1)) || threads=1
  fi
  while read -r k v; do
    old=$(setting "$k")
    [[ $old != "$v" ]] || continue
    set_setting "$k" "$v"; changed=1
    echo "    $k: ${old:-not set} -> $v"
  done <<T
AI_CPUS $ai_cpus
AI_MEMORY ${mem}g
OLLAMA_NUM_THREAD $threads
OLLAMA_FAST_THREADS $quick
AI_PARALLEL $parallel
AI_KV_CACHE $kv
OLLAMA_MODEL $strong
OLLAMA_FAST_MODEL $fast
EMBEDDING_MODEL ${embed:-bge-m3}
T
  set_setting AI_TUNED 1.8.0
  ok "AI settings fit this server: $cpus cores, $ram GB memory"
  TUNED=$changed
}
TUNED=0
# Language models need the AVX2 instructions of the processor. A virtual machine has them only if its settings pass them on.
cpu_ok() { grep -qw avx2 /proc/cpuinfo && grep -qw fma /proc/cpuinfo; }
cpu_advice() {
  warn "This server does not offer the processor instructions AVX2 and FMA: $(lscpu | sed -n 's/^Model name: *//p' | head -n1)"
  echo "             AI answers take about 4 to 9 times as long without them. Nothing in Uplinko Agent can replace them."
  if systemd-detect-virt -q --vm 2>/dev/null; then
    echo "             Proxmox: VM > Hardware > Processors > Type: host, then shut the VM down and start it (a reboot from inside is not enough)."
    echo "             VMware ESXi: shut the VM down, upgrade its hardware version, and switch off EVC or raise its level."
  fi
}
