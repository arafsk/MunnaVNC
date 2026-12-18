#!/usr/bin/env python3
"""X11 clipboard round-trip: local X clipboard <-> RFB client.

Uses the real TigerVNC server and viewer across two X displays so the local
clipboard and the VNC desktop are different X servers. Both directions must
return the same text exactly.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ConfigStore  # noqa: E402
from app.engine import ServerEngine  # noqa: E402
from app.network import find_free_port, port_available  # noqa: E402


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


def start_window_manager(display: str) -> subprocess.Popen | None:
    if shutil.which("openbox") is None:
        return None
    env = dict(os.environ, DISPLAY=display)
    proc = subprocess.Popen(
        ["openbox"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.5)
    if proc.poll() is not None:
        return None
    return proc


def free_display(start: int = 100, end: int = 110) -> str:
    for number in range(start, end + 1):
        if not Path(f"/tmp/.X11-unix/X{number}").exists():
            return f":{number}"
    raise RuntimeError("no free X display found")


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


def wait_for(predicate, timeout: float, interval: float = 0.1):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for condition (last={last!r})")


def wait_clipboard(display: str, expected: str, timeout: float = 10.0) -> None:
    def check() -> bool:
        actual = get_clipboard(display)
        return actual is not None and actual.rstrip("\n") == expected.rstrip("\n")

    wait_for(check, timeout=timeout)


def wait_viewer_ready(log_path: Path, timeout: float = 15.0) -> None:
    def check() -> bool:
        if not log_path.exists():
            return False
        return "Connected to host" in log_path.read_text(errors="replace")

    wait_for(check, timeout=timeout, interval=0.2)


def main() -> int:
    for tool in ("xclip", "vncviewer", "Xvfb", "openbox"):
        if shutil.which(tool) is None:
            print(f"ERROR: {tool} not found (openbox is used to focus the viewer window)", file=sys.stderr)
            return 2

    desktop_display = os.environ.get("DISPLAY", ":99")
    viewer_display = free_display()
    tmp = Path(tempfile.mkdtemp(prefix="freevnc-clip-"))
    viewer_log = tmp / "viewer.log"
    xvfb = None
    wm = None
    viewer = None
    eng = None
    port: int | None = None
    owners: list[subprocess.Popen] = []
    success = False
    try:
        xvfb = start_xvfb(viewer_display)
        wm = start_window_manager(viewer_display)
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
        env = dict(os.environ, DISPLAY=viewer_display)
        with viewer_log.open("w") as log:
            viewer = subprocess.Popen(
                viewer_cmd, env=env, stdout=log, stderr=subprocess.STDOUT
            )
        wait_viewer_ready(viewer_log)
        time.sleep(1.0)  # let the viewer finish connecting and start clipboard sync

        text_to_remote = "MunnaVNC clipboard round-trip\nline two — café ✓"
        owners.append(set_clipboard(viewer_display, text_to_remote))
        wait_clipboard(desktop_display, text_to_remote)
        print("PASS local clipboard -> remote desktop", flush=True)

        text_to_local = "remote to local ✓ café — line 2"
        owners.append(set_clipboard(desktop_display, text_to_local))
        wait_clipboard(viewer_display, text_to_local)
        print("PASS remote desktop -> local clipboard", flush=True)
        success = True
        return 0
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
        if xvfb is not None:
            xvfb.terminate()
            try:
                xvfb.wait(timeout=3)
            except subprocess.TimeoutExpired:
                xvfb.kill()
        if wm is not None:
            wm.terminate()
            try:
                wm.wait(timeout=2)
            except subprocess.TimeoutExpired:
                wm.kill()
        if eng is not None and port is not None:
            time.sleep(0.3)
            if port_available(port):
                print("PASS server stop releases port", flush=True)
            else:
                print("WARNING: test port still bound after stop", file=sys.stderr)
        if viewer_log.exists() and not success:
            print("--- viewer log ---")
            print(viewer_log.read_text(errors="replace")[-4000:])
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())