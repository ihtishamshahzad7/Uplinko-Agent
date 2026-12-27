#!/usr/bin/env bash
# Removes the program. Data is kept unless --delete-data is given and confirmed.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
purge=0; [[ ${1:-} == --delete-data ]] && purge=1
if ((purge)); then
  confirm "This permanently deletes the database, models, settings and secrets. Backups in $BACKUP_DIR stay, and their key moves there too." "DELETE DATA" || die "Cancelled, nothing was changed"
  cp -p "$BACKUP_KEY" "$BACKUP_DIR/backup.key"
  compose down --volumes --remove-orphans
else
  confirm "This stops and removes the program. The database, settings and backups are kept." UNINSTALL || die "Cancelled, nothing was changed"
  compose down --remove-orphans
fi
systemctl disable --now uplinko-agent.service uplinko-wg-status.timer uplinko-backup.timer uplinko-control.path 2>/dev/null || true
rm -f /etc/systemd/system/uplinko-agent.service /etc/systemd/system/uplinko-wg-status.{service,timer} /etc/systemd/system/uplinko-backup.{service,timer} \
      /etc/systemd/system/uplinko-control.{service,path} /etc/letsencrypt/renewal-hooks/deploy/uplinko-agent \
      /etc/tmpfiles.d/uplinko-agent.conf /usr/local/bin/uplinko-agent
systemctl daemon-reload
docker images -q --filter reference="uplinko-agent-*" | sort -u | xargs -r docker image rm -f >/dev/null 2>&1 || true
rm -rf "$APP_DIR" "$APP_DIR.previous"
if ((purge)); then rm -rf "$ETC_DIR" "$STATE_DIR"; echo "Removed, including data."; else echo "Removed. Data is kept; running install.sh again continues with it."; fi
echo "WireGuard and Docker were not touched."
