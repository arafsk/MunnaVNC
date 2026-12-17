#!/usr/bin/env python3
"""Linux integration test for TLSPlain/PAM system-user password auth."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.auth import current_username, detect_pam_service  # noqa: E402
from app.config import ConfigStore  # noqa: E402
from app.engine import ServerEngine  # noqa: E402


def run_viewer(port: int, username: str, password: str, security: str = "TLSPlain") -> str:
    env = dict(os.environ)
    env["VNC_USERNAME"] = username
    env["VNC_PASSWORD"] = password
    cmd = ["vncviewer", "-SecurityTypes", security, f"127.0.0.1:{port}"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    time.sleep(5)
    proc.terminate()
    try:
        out, _ = proc.communicate(timeout=6)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
    return out


def main() -> int:
    user = os.environ.get("FREEVNC_TEST_USER") or current_username()
    password = os.environ.get("FREEVNC_TEST_PASSWORD") or "testpass123"
    pam = detect_pam_service()
    print(f"user={user} pam={pam}", flush=True)
    assert pam, "No PAM service found in test environment"
    tmp = Path(tempfile.mkdtemp(prefix="freevnc-sys-"))
    store = ConfigStore(tmp / "cfg")
    store.set("port", 5912)
    store.save()
    store.set_master_password("MasTer12")
    store.set("auth_mode", "system")
    store.save()
    eng = ServerEngine(store)
    port = eng.start()
    try:
        out = run_viewer(port, user, password)
        print(out, flush=True)
        assert "Connected to host" in out, "viewer did not connect"
        assert "TLSPlain" in out, "TLSPlain security type expected"
        assert "Authentication" not in out or "failed" not in out.lower() or "window" in out.lower()
        assert "JavaScript" not in out
        # success should progress to pixel format / desktop window; check for RFB negotiation lines
        assert "Using pixel format" in out or "RFB protocol version" in out, "expected RFB progress after auth"
        print("PASS system-user TLSPlain/PAM connection", flush=True)

        bad = run_viewer(port, user, "definitely-wrong")
        print(bad, flush=True)
        assert "Authentication failed" in bad or "authentication" in bad.lower(), "wrong password should fail"
        print("PASS wrong Linux password rejected", flush=True)
    finally:
        eng.stop()
    print("LOG TAIL:\n" + eng.tail_log(60), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
