#!/usr/bin/env bash
# Usage: verify-backup.sh [FILE]   Proves that a backup can be restored: decrypts it, restores it into a temporary database, compares it, removes it.
# The running database is only read.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
file=${1:-$(find "$BACKUP_DIR" -name 'uplinko-*.tar.gpg' -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -n1 | cut -d' ' -f2-)}
[[ -n $file && -f $file ]] || die "No backup found. Make one with: sudo uplinko-agent backup"
umask 077
tmp=$(mktemp -d); owner=$(setting DB_OWNER_USER); db=$(setting DB_NAME); check=uplinko_verify
sql() { compose exec -T db psql -U "$owner" -d "$1" -v ON_ERROR_STOP=1 -AtqF' ' -c "$2" </dev/null; }
drop() { compose exec -T db dropdb -U "$owner" --maintenance-db=postgres --if-exists --force "$check" </dev/null >/dev/null 2>&1 || true; }
trap 'rm -rf "$tmp"; drop' EXIT
say "Verifying $(basename "$file")"
gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$BACKUP_KEY" --decrypt "$file" | tar -C "$tmp" -xf - || die "The backup cannot be decrypted"
for f in database.dump uplinko.env certs/server.crt VERSION; do [[ -s $tmp/$f ]] || die "The backup has no $f"; done
grep -q '^CREDENTIAL_KEY=.' "$tmp/uplinko.env" || die "The backup has no key for the stored passwords"
ok "Decrypted; database, settings, key and certificate are there (version $(cat "$tmp/VERSION"))"
drop
compose exec -T db createdb -U "$owner" --maintenance-db=postgres "$check" </dev/null
compose exec -T db pg_restore -U "$owner" -d "$check" --exit-on-error < "$tmp/database.dump" || die "The database in the backup cannot be restored"
counts="select string_agg(format('select %L, count(*) from %I', relname, relname), ' union all ' order by relname) from pg_class where relkind='r' and relnamespace='public'::regnamespace"
sql "$check" "$(sql "$check" "$counts")" | sort > "$tmp/backup.txt"
sql "$db" "$(sql "$db" "$counts")" | sort > "$tmp/live.txt"
bad=$(sql "$check" "select count(*) from documents where encode(sha256(content),'hex') <> sha256")
[[ $bad == 0 ]] || die "$bad documents in the backup are damaged"
ok "Restored: $(wc -l < "$tmp/backup.txt") tables, $(awk '{n+=$2} END {print n}' "$tmp/backup.txt") rows, all documents match their checksum"
if cmp -s "$tmp/backup.txt" "$tmp/live.txt"; then ok "Same number of rows in every table as the running database"
else echo "    Tables that changed since the backup (table, backup, now):"; join -a1 -a2 -e- -o0,1.2,2.2 "$tmp/backup.txt" "$tmp/live.txt" | awk '$2!=$3 {print "      " $0}'; fi
echo "BACKUP VERIFIED: $file"
