#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "==> Starting Xvfb :99"
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp -ac >/tmp/xvfb.log 2>&1 &
XVFB_PID=$!
cleanup() { kill "$XVFB_PID" 2>/dev/null || true; }
trap cleanup EXIT
sleep 1

export DISPLAY=:99
export HOME=/tmp/freevnc-home
mkdir -p "$HOME"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_SESSION_TYPE=x11

echo "==> Core unit tests"
python3 -m unittest discover -s tests -p 'test_core.py' -v

echo "==> UI smoke tests"
python3 -m unittest tests/test_ui_smoke.py -v

echo "==> Linux engine integration test (x0vncserver + vncviewer TLSVnc)"
python3 tests/integration_engine.py

echo "==> System password integration test (TLSPlain + PAM as tester user)"
id -u tester >/dev/null 2>&1 || useradd -m -s /bin/bash tester
echo "tester:testpass123" | chpasswd
rm -rf /tmp/tester-home && mkdir -p /tmp/tester-home && chown -R tester /tmp/tester-home
runuser -u tester -- env \
  DISPLAY=:99 \
  XDG_SESSION_TYPE=x11 \
  HOME=/tmp/tester-home \
  XDG_CONFIG_HOME=/tmp/tester-home/.config \
  FREEVNC_TEST_USER=tester \
  FREEVNC_TEST_PASSWORD=testpass123 \
  python3 tests/integration_system_auth.py

echo "==> All Linux tests passed"
