#!/usr/bin/env python3
"""Linux integration test: real TigerVNC x0vncserver + real TigerVNC vncviewer."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ConfigStore  # noqa: E402
from app.engine import ServerEngine, detect_session  # noqa: E402
from app.network import port_available  # noqa: E402


def run_viewer_test(port: int, password_file: Path, security: str, expected: str) -> str:
    cmd = [
        "vncviewer",
        "-passwd",
        str(password_file),
        "-SecurityTypes",
        security,
        f"127.0.0.1:{port}",
    ]
    print("Running viewer:", " ".join(cmd), flush=True)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    time.sleep(5)
    proc.terminate()
    try:
        out, _ = proc.communicate(timeout=6)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
    print(out)
    if expected not in out:
        raise AssertionError(f"Expected {expected!r} in viewer output")
    return out


def run_plain_viewer_test(port: int, username: str, password: str, expected: str) -> str:
    env = dict(os.environ)
    env["VNC_USERNAME"] = username
    env["VNC_PASSWORD"] = password
    cmd = ["vncviewer", "-SecurityTypes", "TLSPlain", f"127.0.0.1:{port}"]
    print("Running viewer (TLSPlain):", " ".join(cmd), flush=True)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    time.sleep(5)
    proc.terminate()
    try:
        out, _ = proc.communicate(timeout=6)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
    print(out)
    if expected not in out:
        raise AssertionError(f"Expected {expected!r} in viewer output")
    return out


def main() -> int:
    os.environ["DISPLAY"] = os.environ.get("DISPLAY", ":99")
    os.environ["XDG_SESSION_TYPE"] = "x11"
    print("Session:", detect_session(), flush=True)
    tmp = Path(tempfile.mkdtemp(prefix="freevnc-it-"))
    store = ConfigStore(tmp / "cfg")
    store.set("port", 5911)
    store.save()
    store.set_master_password("TestPass")
    eng = ServerEngine(store)
    port = eng.start()
    try:
        assert port == 5911, port
        assert not port_available(port), "server should hold the port"
        out = run_viewer_test(port, store.password_file, "TLSVnc", "Connected to host")
        assert "VeNCrypt" in out and "TLSVnc" in out, "TLSVnc handshake expected"
        print("PASS master-password TLSVnc connection", flush=True)
    finally:
        eng.stop()
    time.sleep(0.5)
    assert port_available(5911), "port should be free after stop"
    print("PASS server stop releases port", flush=True)
    print("LOG TAIL:\n" + eng.tail_log(40), flush=True)

    # Long master password -> TLSPlain with username "master" (patched bundled engine).
    assert os.environ.get("FREEVNC_BUNDLED") == "1", "integration tests require compiled engines"
    tmp2 = Path(tempfile.mkdtemp(prefix="freevnc-it-long-"))
    store2 = ConfigStore(tmp2 / "cfg")
    store2.set("port", 5916)
    store2.save()
    store2.set_master_password("LongMasterPass123!")
    assert store2.master_auth_scheme() == "hash"
    eng2 = ServerEngine(store2)
    port2 = eng2.start()
    try:
        assert port2 == 5916, port2
        out = run_plain_viewer_test(port2, "master", "LongMasterPass123!", "Connected to host")
        assert "TLSPlain" in out, "TLSPlain handshake expected"
        assert "Using pixel format" in out or "RFB protocol version" in out, "auth did not complete"
        print("PASS long master-password TLSPlain connection", flush=True)
    finally:
        eng2.stop()
    time.sleep(0.5)
    assert port_available(5916), "port 5916 should be free after stop"
    print("PASS long-password server stop releases port", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
