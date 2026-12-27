#!/usr/bin/env bash
# Usage: redact-secrets.sh [--apply]   Finds passwords and keys that older versions stored in readable text.
# Without --apply it only reports, and it never prints a secret. With --apply it first makes and verifies a backup.
set -euo pipefail
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
need_root; need_install
case ${1:-} in ""|--apply) ;; *) die "Usage: sudo uplinko-agent redact-secrets [--apply]" ;; esac
if [[ ${1:-} == --apply ]]; then
  bash "$APP_DIR/scripts/backup.sh"
  bash "$APP_DIR/scripts/verify-backup.sh"
fi
out=$(compose run --rm -T migrate python -m app.cli redact-secrets ${1:+"$1"}) || die "Failed, and nothing was changed. The message above says why."
python3 - "$out" <<'P'
import json, sys
r = json.loads(sys.argv[1][sys.argv[1].index("{"):])
print(f"\nChecked {r['rows']} rows and {r['files_checked']} files.")
for k, n in sorted(r["found"].items()):
    print(f"  {'redacted' if r['applied'] else 'found   '}  {k}: {n}")
if not r["found"]:
    print("  No password or key found in stored text.")
if r["recordings"]:
    print(f"  {'deleted ' if r['applied'] else 'found   '}  recordings with a spoken secret: {len(r['recordings'])}")
if r["applied"]:
    print(f"  {r['moved_to_secrets']} original texts were copied, encrypted, to Secrets before the change.")
    print("  Number of rows and checksums of all files compared: unchanged.")
for f in r["files_with_secrets"]:
    print(f"  file      document {f['id']} (network {f['network']}) contains {f['secrets']} secrets. The file itself is not changed; replace it with a clean one.")
for i in r["damaged_files"]:
    print(f"  WARNING   document {i} does not match its checksum")
if r["found"] and not r["applied"]:
    print("\nTo take them out of the stored text: sudo uplinko-agent redact-secrets --apply")
if r["found"] or r["files_with_secrets"]:
    print("\nChange these passwords and keys on the devices: they are also in older backups.")
P
