#!/usr/bin/env bash
# Runs the end-to-end tests on Linux: needs PostgreSQL (as for the server tests), xvfb, dbus, gnome-keyring, webkit2gtk-driver and tauri-driver.
# E2E_PYTHON must have the server requirements, pytest and selenium.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export E2E_PYTHON=${E2E_PYTHON:-python3} E2E_WORK=${E2E_WORK:-$(mktemp -d)} TEST_DB_NAME=${TEST_DB_NAME:-uplinko_e2e}
rm -rf "$E2E_WORK/config" "$E2E_WORK/downloads" "$E2E_WORK/data"; mkdir -p "$E2E_WORK"/{config,downloads,data}
rm -f "$E2E_WORK/ai.log" "$E2E_WORK/serve.log" "$E2E_WORK/releases"
export UPLINKO_TEST_RELEASES=$E2E_WORK/releases UPLINKO_TEST_UPDATE=$E2E_WORK/update-started
export XDG_CONFIG_HOME=$E2E_WORK/config XDG_DATA_HOME=$E2E_WORK/data UPLINKO_TEST_DOWNLOADS=$E2E_WORK/downloads E2E_PDF=$E2E_WORK/source.pdf WEBKIT_DISABLE_COMPOSITING_MODE=1 LIBGL_ALWAYS_SOFTWARE=1 NO_AT_BRIDGE=1
(cd "$here/../../../server" && "$E2E_PYTHON" -c "from tests.test_desktop import pdf; open('$E2E_PDF','wb').write(pdf('Gujrat has router GRT-R1 at 10.50.0.1 with VLAN 510 and LAN 10.51.0.0/24 for Noor Traders'))")
exec xvfb-run -a -s "-screen 0 1440x960x24" dbus-run-session -- bash -c '
  printf test | gnome-keyring-daemon --unlock --components=secrets >/dev/null 2>&1
  tauri-driver >"$E2E_WORK/driver.log" 2>&1 & driver=$!
  trap "kill $driver" EXIT
  sleep 1
  "$E2E_PYTHON" -m pytest -q -x -p no:cacheprovider "$0" "$@"' "$here/${E2E_TEST:-test_app.py}" "$@"
