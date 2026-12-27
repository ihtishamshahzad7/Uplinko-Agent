#!/usr/bin/env bash
# Run from a folder that holds the newer version: sudo bash scripts/upgrade.sh
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=lib.sh
source "$here/scripts/lib.sh"
need_root; need_install
[[ $here != "$APP_DIR" ]] || die "Run this from the folder with the new version (after git pull), not from $APP_DIR"
say "Upgrading $(cat "$APP_DIR/VERSION") to $(cat "$here/VERSION")"
bash "$APP_DIR/scripts/backup.sh"
bash "$here/install.sh" "$@"
echo "The previous program files are in $APP_DIR.previous"
