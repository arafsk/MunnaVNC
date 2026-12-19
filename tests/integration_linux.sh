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
# Container tests run against the compiled (patched) bundled TigerVNC engines.
export FREEVNC_BUNDLED=1

echo "==> Core unit tests"
python3 -m unittest discover -s tests -p 'test_core.py' -v

echo "==> UI smoke tests"
python3 -m unittest tests/test_ui_smoke.py -v

echo "==> File-drop unit + fuzz tests (deterministic, seeded)"
python3 -m unittest tests.test_filedrop tests.test_filedrop_fuzz -v

echo "==> Headless CLI smoke test (--headless --port 5914 --listen localhost)"
rm -rf /tmp/freevnc-headless-home && mkdir -p /tmp/freevnc-headless-home
env \
  DISPLAY=:99 \
  HOME=/tmp/freevnc-headless-home \
  XDG_CONFIG_HOME=/tmp/freevnc-headless-home/.config \
  XDG_SESSION_TYPE=x11 \
  python3 -m app --headless --port 5914 --listen localhost >/tmp/freevnc-headless.log 2>&1 &
HEADLESS_PID=$!
for _ in $(seq 1 40); do
  grep -q "listening on 127.0.0.1:5914" /tmp/freevnc-headless.log 2>/dev/null && break
  sleep 0.25
done
cat /tmp/freevnc-headless.log
grep -q "listening on 127.0.0.1:5914" /tmp/freevnc-headless.log
(ss -ltn 2>/dev/null || netstat -ltn 2>/dev/null) | grep "127.0.0.1:5914"
stat -c '%a' /tmp/freevnc-headless-home/.config/freevnc-server/audit.log | grep -q 600
grep -q "server_started" /tmp/freevnc-headless-home/.config/freevnc-server/audit.log
kill -TERM "$HEADLESS_PID"
wait "$HEADLESS_PID"
grep -q "server_stopped" /tmp/freevnc-headless-home/.config/freevnc-server/audit.log
echo "PASS headless CLI start/stop + audit log"

echo "==> Linux engine integration test (x0vncserver + vncviewer TLSVnc)"
python3 tests/integration_engine.py

echo "==> Tunnel integration test (rathole server+client + x0vncserver + vncviewer through the tunnel)"
python3 tests/integration_tunnel.py

echo "==> File drop integration test (patched engine announcement + draft client upload)"
python3 tests/integration_filedrop.py

echo "==> X11 clipboard round-trip test (x0vncserver + vncviewer + xclip)"
python3 tests/integration_clipboard.py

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

echo "==> Wayland integration test (headless Sway + w0vncserver + vncviewer TLSVnc)"
SWAY_RUNTIME=/tmp/sway-runtime
rm -rf "$SWAY_RUNTIME" && mkdir -p "$SWAY_RUNTIME"
chown tester:tester "$SWAY_RUNTIME" && chmod 700 "$SWAY_RUNTIME"
cat > /tmp/sway-freevnc.conf <<'EOF'
output HEADLESS-1 resolution 1280x800
EOF
chmod 644 /tmp/sway-freevnc.conf
# Sway refuses to run as root, so run it (and the integration test) as tester.
runuser -u tester -- env \
  DISPLAY=:99 \
  HOME=/tmp/tester-home \
  XDG_CONFIG_HOME=/tmp/tester-home/.config \
  XDG_RUNTIME_DIR="$SWAY_RUNTIME" \
  WLR_BACKENDS=headless \
  WLR_RENDERER=pixman \
  WLR_LIBINPUT_NO_DEVICES=1 \
  bash -lc '
set -euo pipefail
sway -c /tmp/sway-freevnc.conf >/tmp/sway.log 2>&1 &
SWAY_PID=$!
trap "kill $SWAY_PID 2>/dev/null || true" EXIT
WL=""
for _ in $(seq 1 60); do
  WL=$(ls "$XDG_RUNTIME_DIR"/wayland-* 2>/dev/null | head -1 || true)
  [ -n "$WL" ] && break
  sleep 0.2
done
if [ -z "$WL" ]; then
  echo "Sway failed to start:" >&2
  cat /tmp/sway.log >&2 || true
  exit 1
fi
export WAYLAND_DISPLAY=$(basename "$WL")
export XDG_SESSION_TYPE=wayland
export XDG_CURRENT_DESKTOP=sway
# Start the D-Bus session after WAYLAND_DISPLAY is known so activated portal
# services inherit it.
dbus-run-session -- python3 tests/integration_wayland.py
'

echo "==> All Linux tests passed"
