#!/usr/bin/env python3
"""Clean-container AppImage check for the file-drop feature.

Runs the built AppImage headless in a minimal Debian container (Xvfb/xauth only,
no host Python/GTK/system TigerVNC), verifies the packaged patched engine
received -FileDropEndpoint, and uploads a file through the app's file-drop
endpoint with the draft client, checking it lands in the configured folder.

Requires the built AppImage (default dist/FreeVNC-Server-x86_64.AppImage; run
./packaging/build_appimage.sh first) and Docker. Set APPIMAGE/CLEAN_IMAGE/CLEAN_PLATFORM
for an aarch64 clean-container run (e.g. APPIMAGE=...aarch64.AppImage
CLEAN_IMAGE=freevnc-clean-arm64 CLEAN_PLATFORM=linux/arm64).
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

APPIMAGE = Path(os.environ.get(
    "APPIMAGE", str(ROOT / "dist" / "FreeVNC-Server-x86_64.AppImage")
)).resolve()
CLEAN_IMAGE = os.environ.get("CLEAN_IMAGE", "freevnc-clean")
CLEAN_PLATFORM = os.environ.get("CLEAN_PLATFORM", "")
CONTAINER = "fv-appimage-test"
MASTER_PASSWORD = "T7pass12"
FD_TOKEN = "appimage-fd-token"

CLEAN_DOCKERFILE = """\
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \\
    xvfb xauth xdotool python3 p7zip-full tigervnc-tools && ln -sf tigervncpasswd /usr/bin/vncpasswd && rm -rf /var/lib/apt/lists/*
"""


def port_open(port: int, timeout: float = 0.5) -> bool:
    with socket.socket() as sock:
        sock.settimeout(timeout)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def wait_port(port: int, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_open(port):
            return True
        time.sleep(0.2)
    return False


def ensure_clean_image() -> None:
    check = subprocess.run(
        ["docker", "image", "inspect", CLEAN_IMAGE],
        capture_output=True,
    )
    if check.returncode == 0:
        probe_cmd = ["docker", "run", "--rm"]
        if CLEAN_PLATFORM:
            probe_cmd += ["--platform", CLEAN_PLATFORM]
        probe_cmd += [CLEAN_IMAGE, "python3", "--version"]
        probe = subprocess.run(probe_cmd, capture_output=True)
        if probe.returncode == 0:
            if not CLEAN_PLATFORM:
                return
            # Rebuild if the cached image predates squashfs-tools (needed for
            # the aarch64 AppImage extraction).
            tool_cmd = probe_cmd[:-1] + ["sh", "-c", "command -v unsquashfs >/dev/null && command -v 7z >/dev/null"]
            tool = subprocess.run(tool_cmd, capture_output=True)
            if tool.returncode == 0:
                return
            subprocess.run(["docker", "rmi", CLEAN_IMAGE], capture_output=True)
    if CLEAN_PLATFORM:
        # GitHub/Host Docker may not have qemu/binfmt registered for the target.
        # Register it before buildx so the arm64 base image can execute /bin/sh.
        subprocess.run(
            ["docker", "run", "--privileged", "--rm", "tonistiigi/binfmt",
             "--install", CLEAN_PLATFORM.split("/")[-1]],
            check=True,
        )
    print("Building clean test image (xvfb/xauth/xdotool/python3)...", flush=True)
    if CLEAN_PLATFORM:
        build_cmd = ["docker", "buildx", "build", "--platform", CLEAN_PLATFORM]
    else:
        build_cmd = ["docker", "build"]
    build_cmd += ["-t", CLEAN_IMAGE, "-"]
    subprocess.run(
        build_cmd,
        input=CLEAN_DOCKERFILE,
        text=True,
        check=True,
    )


def container_exec(*args: str) -> str:
    result = subprocess.run(
        ["docker", "exec", CONTAINER, *args],
        capture_output=True,
        text=True,
    )
    return (result.stdout + result.stderr)


def main() -> int:
    if not APPIMAGE.is_file():
        print(f"missing {APPIMAGE}; run ./packaging/build_appimage.sh first", file=sys.stderr)
        return 1
    ensure_clean_image()
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    for port in (5900, 5902):
        deadline = time.time() + 10
        while time.time() < deadline and port_open(port):
            time.sleep(0.2)

    tmp = Path(tempfile.mkdtemp(prefix="freevnc-appimage-"))
    config_dir = tmp / "config"
    config_dir.mkdir()
    inbox = config_dir / "inbox"
    inbox.mkdir()
    store = ConfigStore(config_dir)
    store.set("port", 5900)
    store.set("listen_mode", "lan")
    store.set_master_password(MASTER_PASSWORD)
    store.save_filedrop(
        {
            "enabled": True,
            "port": 5902,
            "target_dir": "/config/inbox",
            "policy": "auto",
            "token": FD_TOKEN,
        }
    )

    if CLEAN_PLATFORM:
        # The target-arch AppImage cannot execute on the host; extract/verify inside
        # the container after it starts (see the check below).
        pass
    else:
        extract_root = tmp / "extract"
        extract_root.mkdir()
        subprocess.run([str(APPIMAGE), "--appimage-extract"], cwd=extract_root, check=True)
        licenses = extract_root / "squashfs-root/usr/share/freevnc/licenses"
        for name in (
            "TIGERVNC-LICENCE.txt",
            "TIGERVNC-SOURCE-OFFER.txt",
            "THIRD_PARTY_NOTICE.txt",
            "RATHOLE-APACHE-2.0.txt",
        ):
            assert (licenses / name).is_file(), f"AppImage is missing {name}"
        assert "GNU GENERAL PUBLIC LICENSE" in (licenses / "TIGERVNC-LICENCE.txt").read_text(errors="ignore")
        print("PASS AppImage bundles TigerVNC GPL license, source offer, and third-party notice", flush=True)

    if CLEAN_PLATFORM:
        # Do not execute the AppImage runtime in the target container (some
        # type2 runtimes fail under qemu); let 7z extract the AppImage payload.
        extraction = (
            "cd /tmp && 7z x -y /app/FreeVNC-Server.AppImage -o/tmp/squashfs-root >/tmp/extract.log 2>&1; "
        )
    else:
        extraction = (
            "cd /tmp && /app/FreeVNC-Server.AppImage --appimage-extract >/tmp/extract.log 2>&1; "
        )
    command = (
        "Xvfb :99 -screen 0 1280x800x24 -nolisten tcp -ac >/tmp/xvfb.log 2>&1 & "
        "sleep 1; "
        + extraction +
        "export PATH=/usr/bin:/bin FREEVNC_BIN_DIR=/tmp/squashfs-root/usr/bin FREEVNC_BUNDLED=1 "
        "LD_LIBRARY_PATH=/tmp/squashfs-root/usr/lib/freevnc "
        "DISPLAY=:99 FREEVNC_CONFIG_DIR=/config HOME=/tmp; "
        "/tmp/squashfs-root/usr/bin/freevnc-server/freevnc-server --headless --port 5900 >/tmp/app.log 2>&1 & "
        "sleep 3600"
    )
    run_cmd = ["docker", "run", "--name", CONTAINER]
    if CLEAN_PLATFORM:
        run_cmd += ["--platform", CLEAN_PLATFORM]
    proc = subprocess.Popen(
        run_cmd + [
            "-v",
            f"{config_dir}:/config",
            "-v",
            f"{APPIMAGE}:/app/FreeVNC-Server.AppImage:ro",
            "-v",
            f"{ROOT}:/repo:ro",
            "-p",
            "127.0.0.1:5900:5900",
            "-p",
            "127.0.0.1:5902:5902",
            CLEAN_IMAGE,
            "bash",
            "-lc",
            command,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    success = False
    try:
        assert wait_port(5900, 30), "VNC port did not open"
        assert wait_port(5902, 20), "file-drop port did not open"
        print("PASS AppImage starts the patched engine and file-drop endpoint in a clean container", flush=True)

        engine_cmd = container_exec(
            "sh",
            "-c",
            "for f in /proc/[0-9]*/cmdline; do "
            "tr '\\0' ' ' < \"$f\" 2>/dev/null | grep -q FileDropEndpoint && echo \"$f\"; done",
        )
        assert engine_cmd.strip(), "no engine process with -FileDropEndpoint"
        print("PASS AppImage bundles the patched engine and passes -FileDropEndpoint", flush=True)

        

        deadline = time.time() + 20
        fd_ready = False
        while time.time() < deadline:
            probe = subprocess.run(
                ["docker", "exec", CONTAINER, "bash", "-c",
                 "timeout 2 bash -c '</dev/tcp/127.0.0.1/5902' 2>/dev/null"],
                capture_output=True,
            )
            if probe.returncode == 0:
                fd_ready = True
                break
            time.sleep(0.2)
        assert fd_ready, "file-drop endpoint not listening inside the container"
        print("PASS AppImage file-drop endpoint listening inside the clean container", flush=True)

        upload = subprocess.run(
            [
                "docker",
                "exec",
                CONTAINER,
                "python3",
                "/repo/tests/appimage_upload_check.py",
                FD_TOKEN,
                "/config/inbox",
            ],
            capture_output=True,
            text=True,
        )
        if CLEAN_PLATFORM:
            licenses = "/tmp/squashfs-root/usr/share/freevnc/licenses"
            for name in (
                "TIGERVNC-LICENCE.txt",
                "TIGERVNC-SOURCE-OFFER.txt",
                "THIRD_PARTY_NOTICE.txt",
                "RATHOLE-APACHE-2.0.txt",
            ):
                assert container_exec("test", "-f", f"{licenses}/{name}").strip() == "", f"AppImage is missing {name}"
            assert "GNU GENERAL PUBLIC LICENSE" in container_exec(
                "grep", "-a", "GNU GENERAL PUBLIC LICENSE", f"{licenses}/TIGERVNC-LICENCE.txt"
            )
            print("PASS AppImage bundles TigerVNC GPL license, source offer, and third-party notice (arm64 container)", flush=True)

        assert upload.returncode == 0 and "PASS" in upload.stdout, upload.stdout + upload.stderr
        uploaded = container_exec("cat", "/config/inbox/appimage-upload.txt")
        assert uploaded == "uploaded through the AppImage in a clean container\n"
        print("PASS draft client uploads through the AppImage endpoint and the file lands", flush=True)
        success = True
        return 0
    finally:
        if not success:
            print(
                "app log:\n"
                + container_exec("cat", "/tmp/app.log")[-4000:]
                + "\nserver log:\n"
                + container_exec("cat", "/config/server.log")[-4000:],
                file=sys.stderr,
            )
        subprocess.run(["docker", "stop", "-t", "5", CONTAINER], capture_output=True)
        subprocess.run(["docker", "kill", CONTAINER], capture_output=True)
        proc.wait(timeout=10)
        if os.environ.get("KEEP_APPIMAGE_TEST"):
            print(f"artifacts kept in {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())