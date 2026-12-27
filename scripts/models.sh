#!/usr/bin/env bash
# Downloads the language model and the speech model that are named in the settings file.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
compose up -d ollama api
model=$(setting OLLAMA_MODEL); model=${model:-qwen3:8b}
for _ in {1..20}; do compose exec -T ollama ollama list >/dev/null 2>&1 && break; sleep 2; done
echo "Downloading language model $model ..."
compose exec -T ollama ollama pull "$model"
compose exec -T api python -m app.cli download-voice-model
