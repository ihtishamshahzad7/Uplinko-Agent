#!/usr/bin/env bash
# Encrypted backup of the database, settings and certificate. Keeps the newest 14.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
umask 077
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
compose exec -T db pg_dump -Fc -U "$(setting DB_OWNER_USER)" "$(setting DB_NAME)" > "$tmp/database.dump"
[[ -s $tmp/database.dump ]] || die "The database dump is empty"
cp "$ENV_FILE" "$tmp/uplinko.env"; cp -r "$ETC_DIR/certs" "$tmp/certs"; cp "$APP_DIR/VERSION" "$tmp/VERSION"
mkdir -p "$BACKUP_DIR"
out=$BACKUP_DIR/uplinko-$(date +%Y%m%d-%H%M%S).tar.gpg
tar -C "$tmp" -cf - . | gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-file "$BACKUP_KEY" --symmetric --cipher-algo AES256 -o "$out.part"
mv "$out.part" "$out"
find "$BACKUP_DIR" -name 'uplinko-*.tar.gpg' -printf '%T@ %p\n' | sort -rn | tail -n +15 | cut -d' ' -f2- | xargs -r rm --
python3 "$APP_DIR/deployment/ubuntu/control.py" list || true
echo "Backup written: $out ($(du -h "$out" | cut -f1))"
