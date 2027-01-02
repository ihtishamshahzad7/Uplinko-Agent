#!/usr/bin/env bash
# The acceptance tests of the assistant with the real model, AI process and database of this server, also after a restart of the AI service.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
out=$STATE_DIR/test-ai.txt
quiet() { grep -v ' INFO \| WARNING ' || true; }
{
  echo "Uplinko Agent $(cat "$APP_DIR/VERSION"), $(date '+%Y-%m-%d %H:%M %Z')"
  echo "Server: $(nproc) processors ($(lscpu | sed -n 's/^Model name: *//p' | head -n1)), $(free -g | awk '/^Mem/{print $2 " GB memory, " $7 " GB free"} /^Swap/{print "swap in use: " $3 " GB"}' | paste -sd, -)"
  cpu_ok || cpu_advice
  bad=0
  compose exec -T ai python -m app.cli test-ai --part first </dev/null 2>&1 | quiet || bad=1
  echo; echo "AI service under load: $(docker stats --no-stream --format 'processor {{.CPUPerc}}, memory {{.MemUsage}}' uplinko-agent-ollama-1)"
  echo; echo "7. Restarting the AI service"
  compose restart ollama >/dev/null 2>&1
  for _ in {1..40}; do compose exec -T ollama ollama list >/dev/null 2>&1 </dev/null && break; sleep 1; done
  compose exec -T ai python -m app.cli test-ai --part restarted </dev/null 2>&1 | quiet || bad=1
  echo; echo "Log of the AI process:"
  compose logs --no-log-prefix --tail 400 ai 2>/dev/null | grep 'AI request\|AI models ready' | tail -n 25
  echo; if ((bad)); then echo "RESULT: NOT all tests passed"; else echo "RESULT: all tests passed"; fi
} 2>&1 | tee "$out"
chmod 600 "$out"
echo "Saved in $out"
tail -n1 "$out" | grep -qx 'RESULT: all tests passed'
