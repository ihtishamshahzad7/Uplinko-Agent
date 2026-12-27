#!/usr/bin/env bash
# Usage: restore.sh FILE [--key-file KEY]   Replaces the current database with the one in the backup.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
file=${1:?Give the backup file}; key=$BACKUP_KEY
[[ ${2:-} != --key-file ]] || key=${3:?}
[[ -f $file ]] || die "File not found: $file"
umask 077
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$key" --decrypt "$file" | tar -C "$tmp" -xf - || die "The backup cannot be read. Is this the right key?"
[[ -s $tmp/database.dump ]] || die "The backup has no database"
if [[ ${UPLINKO_YES:-} != 1 ]]; then
  confirm "This replaces ALL current data with the backup $(basename "$file") (version $(cat "$tmp/VERSION"))." RESTORE || die "Cancelled, nothing was changed"
fi
say "Saving the current state first"; bash "$APP_DIR/scripts/backup.sh"
owner=$(setting DB_OWNER_USER); db=$(setting DB_NAME)
say "Restoring"
parts=(api ai worker); [[ -z $(setting SYSLOG_PORT) ]] || parts+=(syslog)
compose stop "${parts[@]}" >/dev/null 2>&1
compose exec -T db dropdb -U "$owner" --maintenance-db=postgres --if-exists --force "$db"
compose exec -T db createdb -U "$owner" --maintenance-db=postgres "$db"
compose exec -T db pg_restore -U "$owner" -d "$db" --exit-on-error < "$tmp/database.dump"
# Device passwords in the backup are encrypted with the backup's own key.
set_setting CREDENTIAL_KEY "$(sed -n 's/^CREDENTIAL_KEY=//p' "$tmp/uplinko.env" | tail -n1)"
compose run --rm -T migrate
compose up -d
wait_healthy api 180 || die "Restored, but the application did not start. See: sudo uplinko-agent logs api"
say "Restore finished"
