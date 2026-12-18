#!/usr/bin/env python3
"""X11 clipboard round-trip: local X clipboard <-> RFB client.

Starts a private desktop Xvfb and a private viewer Xvfb so the local clipboard
and the VNC desktop are different X servers, then uses the real TigerVNC server
and viewer. Both directions must return the same text exactly (no newline
normalization). The test is self-contained and uses the compiled bundled engine
(FREEVNC_BUNDLED=1, also set here).

Run via ``tests/integration_linux.sh`` or directly:
    FREEVNC_BUNDLED=1 python3 tests/integration_clipboard.py

FREEVNC_BUNDLED is inherited from the harness: ``1`` selects the compiled
bundled engine (which does not accept -fg), while an unset value selects the
system engine wrapper (which needs -fg). Do not force it here.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ConfigStore  # noqa: E402
from app.engine import ServerEngine  # noqa: E402
from app.network import find_free_port  # noqa: E402


def start_xvfb(display: str) -> subprocess.Popen:
    proc = subprocess.Popen(
        ["Xvfb", display, "-screen", "0", "1280x800x24", "-nolisten", "tcp", "-ac"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    socket = Path(f"/tmp/.X11-unix/X{display.lstrip(':')}")
    deadline = time.time() + 5
    while time.time() < deadline:
        if socket.exists() and proc.poll() is None:
            return proc
        if proc.poll() is not None:
            raise RuntimeError(f"Xvfb {display} exited with {proc.returncode}")
        time.sleep(0.05)
    proc.kill()
    raise RuntimeError(f"Xvfb {display} did not create {socket}")


def start_window_manager(display: str) -> subprocess.Popen:
    if shutil.which("openbox") is None:
        raise RuntimeError("openbox not found (needed to focus the viewer window)")
    env = dict(os.environ, DISPLAY=display)
    proc = subprocess.Popen(
        ["openbox"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.5)
    if proc.poll() is not None:
        raise RuntimeError(f"openbox on {display} exited during startup")
    return proc


def free_display(start: int = 100, end: int = 110) -> str:
    """Return a display number with neither a socket nor a stale lock."""
    for number in range(start, end + 1):
        if Path(f"/tmp/.X11-unix/X{number}").exists():
            continue
        if Path(f"/tmp/.X{number}-lock").exists():
            continue
        return f":{number}"
    raise RuntimeError(f"no free X display in :{start}-:{end}")


def port_listening(port: int) -> bool:
    """True if something is accepting connections on the loopback port.

    Uses connect() rather than bind() so a TIME_WAIT socket from a closed
    connection is not mistaken for a live server.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def set_clipboard(display: str, text: str) -> subprocess.Popen:
    proc = subprocess.Popen(
        ["xclip", "-display", display, "-selection", "clipboard"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    if proc.stdin is not None:
        try:
            proc.stdin.write(text)
            proc.stdin.close()
        except BrokenPipeError:
            pass
    time.sleep(0.2)
    return proc


def get_clipboard(display: str) -> str | None:
    proc = subprocess.run(
        ["xclip", "-display", display, "-selection", "clipboard", "-o"],
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def wait_for(predicate, timeout: float, interval: float = 0.1, description: str = "condition"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description} (last={last!r})")


def wait_clipboard(display: str, expected: str, label: str, timeout: float = 10.0) -> None:
    """Wait for an exact clipboard match; xclip does not add a trailing newline."""

    def check() -> bool:
        return get_clipboard(display) == expected

    wait_for(
        check,
        timeout=timeout,
        interval=0.1,
        description=f"clipboard {label} on {display}",
    )


def wait_viewer_ready(log_path: Path, timeout: float = 15.0) -> None:
    def check() -> bool:
        if not log_path.exists():
            return False
        return "Connected to host" in log_path.read_text(errors="replace")

    wait_for(check, timeout=timeout, interval=0.2, description="viewer connection")


def main() -> int:
    for tool in ("xclip", "vncviewer", "Xvfb", "openbox"):
        if shutil.which(tool) is None:
            print(f"ERROR: {tool} not found (openbox is used to focus the viewer window)", file=sys.stderr)
            return 2

    # Private displays: the harness display is intentionally not reused, so the
    # engine cannot inherit an unrelated DISPLAY and the two clipboards are
    # guaranteed to be different X servers.
    desktop_display = free_display(90, 99)
    viewer_display = free_display(100, 110)
    if desktop_display == viewer_display:
        print("ERROR: desktop and viewer displays collided", file=sys.stderr)
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="freevnc-clip-"))
    viewer_log = tmp / "viewer.log"
    desktop_xvfb = None
    viewer_xvfb = None
    wm = None
    viewer = None
    eng = None
    port: int | None = None
    owners: list[subprocess.Popen] = []
    success = False
    error: BaseException | None = None
    old_env = {
        key: os.environ.get(key)
        for key in ("DISPLAY", "XDG_SESSION_TYPE", "WAYLAND_DISPLAY", "FREEVNC_BUNDLED")
    }
    try:
        desktop_xvfb = start_xvfb(desktop_display)
        viewer_xvfb = start_xvfb(viewer_display)
        wm = start_window_manager(viewer_display)

        # The engine must see the private desktop display, not the ambient one.
        os.environ["DISPLAY"] = desktop_display
        os.environ["XDG_SESSION_TYPE"] = "x11"
        os.environ.pop("WAYLAND_DISPLAY", None)
        # FREEVNC_BUNDLED is inherited from the harness. Do not force it: the
        # bundled engine rejects -fg, while the system wrapper requires it.

        store = ConfigStore(tmp / "cfg")
        port = find_free_port(5921, 5930)
        store.set("port", port)
        store.save()
        store.set_master_password("ClipTest")
        eng = ServerEngine(store)
        port = eng.start()
        assert port is not None

        viewer_cmd = [
            "vncviewer",
            "-passwd",
            str(store.password_file),
            "-SecurityTypes",
            "TLSVnc",
            "-SendClipboard",
            "-AcceptClipboard",
            f"127.0.0.1:{port}",
        ]
        env = dict(os.environ, DISPLAY=viewer_display, XDG_SESSION_TYPE="x11")
        with viewer_log.open("w") as log:
            viewer = subprocess.Popen(
                viewer_cmd, env=env, stdout=log, stderr=subprocess.STDOUT
            )
        wait_viewer_ready(viewer_log)

        # A sentinel round-trip proves clipboard sync is live before the real
        # assertions; no fixed sleep is used.
        sentinel = f"munna-clipboard-sentinel-{os.getpid()}-{time.time_ns()}"
        owners.append(set_clipboard(viewer_display, sentinel))
        wait_clipboard(desktop_display, sentinel, "sentinel local -> remote")
        print("PASS clipboard sync ready", flush=True)

        text_to_remote = "MunnaVNC clipboard round-trip\nline two — café ✓"
        owners.append(set_clipboard(viewer_display, text_to_remote))
        wait_clipboard(desktop_display, text_to_remote, "local -> remote")
        print("PASS local clipboard -> remote desktop", flush=True)

        text_to_local = "remote to local ✓ café — line 2"
        owners.append(set_clipboard(desktop_display, text_to_local))
        wait_clipboard(viewer_display, text_to_local, "remote -> local")
        print("PASS remote desktop -> local clipboard", flush=True)
        success = True
    except BaseException as exc:  # noqa: BLE001 - report and clean up, then exit 1
        error = exc
    finally:
        if viewer is not None:
            viewer.terminate()
            try:
                viewer.wait(timeout=5)
            except subprocess.TimeoutExpired:
                viewer.kill()
                viewer.wait(timeout=2)
        for owner in owners:
            if owner.poll() is None:
                owner.terminate()
                try:
                    owner.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    owner.kill()
        if eng is not None:
            eng.stop()
        if viewer_xvfb is not None:
            viewer_xvfb.terminate()
            try:
                viewer_xvfb.wait(timeout=3)
            except subprocess.TimeoutExpired:
                viewer_xvfb.kill()
        if desktop_xvfb is not None:
            desktop_xvfb.terminate()
            try:
                desktop_xvfb.wait(timeout=3)
            except subprocess.TimeoutExpired:
                desktop_xvfb.kill()
        if wm is not None:
            wm.terminate()
            try:
                wm.wait(timeout=2)
            except subprocess.TimeoutExpired:
                wm.kill()
        if eng is not None and port is not None:
            deadline = time.time() + 3
            while time.time() < deadline and port_listening(port):
                time.sleep(0.2)
            if port_listening(port):
                print(f"FAIL: test port {port} still listening after stop", file=sys.stderr)
                success = False
            elif success:
                print("PASS server stop releases port", flush=True)
            else:
                print("INFO: server stopped and port released", flush=True)
        if viewer_log.exists() and not success:
            print("--- viewer log ---")
            print(viewer_log.read_text(errors="replace")[-4000:])
        if eng is not None and not success:
            print("--- engine log ---")
            try:
                print(eng.tail_log(40))
            except Exception:
                pass
        if error is not None:
            print(f"FAIL: {error}", file=sys.stderr)
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(tmp, ignore_errors=True)

    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())