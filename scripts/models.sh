#!/usr/bin/env bash
# Downloads the language models, the search model and the speech model that are named in the settings.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
compose up -d ollama api
for _ in {1..20}; do compose exec -T ollama ollama list >/dev/null 2>&1 && break; sleep 2; done
model=$(setting OLLAMA_MODEL); model=${model:-qwen3:4b-instruct}
fast=$(setting OLLAMA_FAST_MODEL); [[ $fast != off ]] || fast=""
have() { compose exec -T ollama ollama list </dev/null 2>/dev/null | awk 'NR > 1 {print $1}'; }
# The model of the settings file, and those that an administrator chose in the program.
chosen=$(compose exec -T api python -m app.cli ai-models 2>/dev/null </dev/null | tr -d '\r' || true)
for m in $(printf '%s\n' "$fast" "$model" "$chosen" | awk 'NF && !seen[$0]++' ); do
  [[ $m =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]*$ ]] || continue
  echo "Downloading language model $m ..."
  compose exec -T ollama ollama pull "$m" </dev/null && continue
  # The name of this size changed between releases of the model; the plain name always exists.
  if [[ $m == qwen3:4b-instruct ]] && compose exec -T ollama ollama pull qwen3:4b </dev/null; then
    set_setting OLLAMA_MODEL qwen3:4b; compose up -d api ai worker; warn "qwen3:4b-instruct is not offered any more; qwen3:4b is used"
  else die "The model $m could not be downloaded. Check the internet connection of the server, then run again: sudo uplinko-agent models"; fi
done
embed=$(setting EMBEDDING_MODEL); embed=${embed:-bge-m3}
if [[ $embed != off ]]; then
  echo "Downloading $embed, for search by meaning ..."
  compose exec -T ollama ollama pull "$embed" </dev/null || echo "Not installed. The search uses words only."
fi
for m in $(have); do
  case "$m" in "$model"|"$fast"|"$embed"|"$embed:latest") ;;
    *) grep -qxF "$m" <<<"$chosen" || echo "$m is installed but not used any more. To free its space: sudo docker exec uplinko-agent-ollama-1 ollama rm $m" ;; esac
done
compose exec -T api python -m app.cli download-voice-model
