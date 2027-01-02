#!/usr/bin/env bash
# Measures language models on this server. --choose downloads the candidates, compares them, and uses the best ones.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
if [[ ${1:-} != --choose ]]; then exec docker exec uplinko-agent-ai-1 python -m app.cli benchmark "$@"; fi
shift
cpu_ok || cpu_advice
candidates=qwen3:1.7b,qwen3:4b-instruct
while (($#)); do case $1 in
  --add) candidates+=",${2:?Give the names of more models}"; shift 2 ;;
  *) die "Unknown option $1. Use: uplinko-agent benchmark --choose [--add MODEL,MODEL]" ;;
esac; done
ollama() { compose exec -T ollama ollama "$@" </dev/null; }
before=$(ollama list | awk 'NR > 1 {print $1}')
names=()
for m in ${candidates//,/ }; do
  [[ $m =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]*$ ]] || die "This is not a name of a model: $m"
  if grep -qxF "$m" <<<"$before"; then names+=("$m"); continue; fi
  echo "Downloading $m ..."
  if ollama pull "$m"; then names+=("$m"); else warn "$m could not be downloaded; it is left out"; fi
done
((${#names[@]})) || die "No model to compare"
# The rest of the processors belongs to the model for conversation.
quick=$(setting OLLAMA_FAST_THREADS); max=$(setting AI_CPUS); max=$((${max%%.*} - ${quick:-0})); ((max >= 1)) || max=1
counts=""
for n in 4 6 8 10 12 16 20 24 32; do ((n > max)) || counts+="$n,"; done
[[ -n $counts ]] || counts=$max
list=$(IFS=,; echo "${names[*]}")
log=$(mktemp)
echo "Comparing $list. This takes 10 to 40 minutes; the Agent answers slowly meanwhile."
compose exec -T ai python -m app.cli benchmark --models "$list" --select --threads "${counts%,}" </dev/null 2>&1 | tee "$log" | grep -v '^CHOSEN\|^{' || true
read -r _ talk plan threads < <(grep '^CHOSEN ' "$log" | tail -n1) || die "The comparison did not finish. Nothing was changed."
install -m 600 "$log" "$STATE_DIR/benchmark.txt"; rm -f "$log"
set_setting OLLAMA_FAST_MODEL "$talk"; set_setting OLLAMA_MODEL "$plan"; set_setting OLLAMA_NUM_THREAD "$threads"; set_setting AI_TUNED 1.8.0
if [[ $talk == "$plan" ]]; then set_setting AI_PARALLEL 2; else set_setting AI_PARALLEL 1; fi
compose up -d >/dev/null 2>&1
for m in "${names[@]}"; do   # only what this comparison downloaded
  [[ $m == "$talk" || $m == "$plan" ]] || grep -qxF "$m" <<<"$before" || { ollama rm "$m" >/dev/null && echo "$m was downloaded only for the comparison and is removed again."; }
done
ok "In use now: $talk for conversation, $plan for planning, $threads threads. Details: $STATE_DIR/benchmark.txt"
