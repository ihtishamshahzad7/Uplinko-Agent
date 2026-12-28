#!/usr/bin/env bash
# Goes back to the version that ran before the last upgrade. Keeps the records; only what the newer version added is removed.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
old=$APP_DIR.previous
[[ -f $old/VERSION && -d $old/server/migrations/versions ]] || die "There is no earlier version in $old"
now=$(cat "$APP_DIR/VERSION"); then=$(cat "$old/VERSION")
[[ $now != "$then" ]] || die "The earlier version in $old is also $then"
last() { find "$1/server/migrations/versions" -maxdepth 1 -name '[0-9]*.py' -printf '%f\n' | sort | tail -n1 | cut -d_ -f1; }
from=$(last "$APP_DIR"); to=$(last "$old")
echo "From $now to $then."
if [[ $from != "$to" ]]; then
  echo "What only $now can store is removed from the database (groups of devices, plans of instructions, search index). Notes, devices and all other records stay."
fi
if [[ ${UPLINKO_YES:-} != 1 ]]; then confirm "A backup is made first." ROLLBACK || die "Cancelled, nothing was changed"; fi
bash "$APP_DIR/scripts/backup.sh"
bash "$APP_DIR/scripts/verify-backup.sh"
work=$(mktemp -d /opt/.uplinko-rollback.XXXX); trap 'rm -rf "$work"' EXIT
cp -a "$old/." "$work/"
if [[ $from != "$to" ]]; then
  say "Taking back the database changes"
  parts=(api ai worker); [[ -z $(setting SYSLOG_PORT) ]] || parts+=(syslog)
  compose stop "${parts[@]}" >/dev/null 2>&1
  compose run --rm -T migrate alembic downgrade "$to"
fi
bash "$work/install.sh" --skip-models
say "Running version $(cat "$APP_DIR/VERSION")"
