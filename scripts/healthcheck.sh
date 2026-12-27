#!/usr/bin/env bash
# Old name, kept so that existing calls still work.
exec bash "$(dirname "${BASH_SOURCE[0]}")/health-check.sh" "$@"
