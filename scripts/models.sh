#!/usr/bin/env bash
# Downloads the language models, the search model and the speech model that are named in the settings.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
compose up -d ollama api
for _ in {1..20}; do compose exec -T ollama ollama list >/dev/null 2>&1 && break; sleep 2; done
model=$(setting OLLAMA_MODEL); model=${model:-qwen3:8b}
# The model of the settings file, and those that an administrator chose in the program.
chosen=$(compose exec -T api python -m app.cli ai-models 2>/dev/null </dev/null | tr -d '\r' || true)
for m in $(printf '%s\n' "$model" "$chosen" | sort -u); do
  [[ $m =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]*$ ]] || continue
  echo "Downloading language model $m ..."
  compose exec -T ollama ollama pull "$m" </dev/null
done
embed=$(setting EMBEDDING_MODEL); embed=${embed:-bge-m3}
if [[ $embed != off ]]; then
  echo "Downloading $embed, for search by meaning ..."
  compose exec -T ollama ollama pull "$embed" </dev/null || echo "Not installed. The search uses words only."
fi
compose exec -T api python -m app.cli download-voice-model
