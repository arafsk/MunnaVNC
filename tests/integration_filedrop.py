#!/usr/bin/env python3
"""Integration: the patched x0vncserver announces the draft file-drop endpoint,
and a draft client can offer and upload a file through it.

The engine runs with -SecurityTypes None so the minimal draft client (which
implements only None security) can reach SetEncodings; the announcement and
upload path are independent of authentication.
"""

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

from app.config import ConfigStore
from app.filedrop.cert import make_endpoint_cert
from app.filedrop.endpoint import FileDropEndpoint
from tests.draft_client import DraftClient, entry_for_path


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_port(port: int, process: subprocess.Popen, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"engine exited with {process.returncode}")
        with socket.socket() as sock:
            sock.settimeout(0.2)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise RuntimeError(f"engine did not listen on port {port}")


def start_engine(engine: str, display: str, port: int, extra: list[str],
                 log_path: Path) -> subprocess.Popen:
    log = open(log_path, "wb")
    proc = subprocess.Popen(
        [engine, "-display", display, "-rfbport", str(port),
         "-SecurityTypes", "None", *extra],
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    proc._log = log  # keep the handle open until teardown
    return proc


def stop_engine(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
    proc._log.close()


def wait_for_log(log_path: Path, needle: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            text = log_path.read_text(errors="replace")
        except OSError:
            text = ""
        if needle in text:
            return
        time.sleep(0.1)
    raise RuntimeError(f"timed out waiting for {needle!r} in {log_path}")


def port_closed(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def upload_via_endpoint(endpoint_url: str, token: str, source: Path) -> None:
    client = DraftClient("127.0.0.1", 1)
    client.endpoint_url = endpoint_url
    client.token = token
    response = client.send_offers([entry_for_path(source)])
    entry = response["files"][0]
    assert entry["result"] == "accept", entry
    client.upload_tus(source, entry["upload"]["url"])


def test_headless_app_filedrop_e2e(tmp: Path) -> None:
    cfg_dir = tmp / "app-cfg"
    store = ConfigStore(cfg_dir)
    vnc_port = free_port()
    fd_port = free_port()
    store.set("port", vnc_port)
    store.set("listen_mode", "localhost")
    store.set_master_password("abcd")
    store.save_filedrop(
        {
            "enabled": True,
            "port": fd_port,
            "target_dir": str(tmp / "app-inbox"),
            "policy": "auto",
            "token": "headless-fd-token",
        }
    )
    store.ensure_filedrop_cert()
    env = os.environ.copy()
    env.update(
        {
            "FREEVNC_CONFIG_DIR": str(cfg_dir),
            "HOME": str(tmp),
            "DISPLAY": os.environ.get("DISPLAY", ":99"),
            "XDG_SESSION_TYPE": "x11",
            "FREEVNC_BUNDLED": "1",
        }
    )
    log_path = tmp / "app.log"
    log = open(log_path, "wb")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "app",
            "--headless",
            "--port",
            str(vnc_port),
            "--listen",
            "localhost",
        ],
        stdout=log,
        stderr=subprocess.STDOUT,
        env=env,
    )
    try:
        wait_for_log(log_path, "File drop: listening", timeout=20)
        source = tmp / "hello-headless.txt"
        source.write_bytes(b"hello through the app headless server\n")
        upload_via_endpoint(f"https://127.0.0.1:{fd_port}/", "headless-fd-token", source)
        assert (tmp / "app-inbox" / "hello-headless.txt").read_bytes() == source.read_bytes()
        print("PASS headless app runs the file-drop endpoint and accepts an upload")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        log.close()
    deadline = time.time() + 5
    while time.time() < deadline and not port_closed(fd_port):
        time.sleep(0.1)
    assert port_closed(fd_port), "file-drop port still open after shutdown"
    print("PASS headless app stops the file-drop endpoint on exit")


def main() -> int:
    if os.environ.get("FREEVNC_BUNDLED") != "1":
        print("SKIP: set FREEVNC_BUNDLED=1 (compiled engines)", file=sys.stderr)
        return 0
    engine = shutil.which("x0vncserver") or "/usr/local/bin/x0vncserver"
    if not Path(engine).exists():
        print(f"SKIP: no x0vncserver at {engine}", file=sys.stderr)
        return 0
    os.environ.setdefault("DISPLAY", ":99")
    os.environ["XDG_SESSION_TYPE"] = "x11"

    tmp = Path(tempfile.mkdtemp(prefix="freevnc-it-filedrop-"))
    try:
        cert = tmp / "tls" / "cert.pem"
        key = tmp / "tls" / "key.pem"
        cert.parent.mkdir()
        make_endpoint_cert(cert, key, ["localhost", "127.0.0.1"])
        target = tmp / "inbox"
        target.mkdir()

        token = "integration-token-0123456789"
        endpoint = FileDropEndpoint(
            {
                "port": 0,
                "bind_host": "127.0.0.1",
                "target_dir": str(target),
                "policy": "auto",
                "token": token,
                "cert_path": str(cert),
                "key_path": str(key),
                "max_file": 1024 * 1024,
                "max_total": 4 * 1024 * 1024,
            }
        )
        endpoint.start()
        try:
            endpoint_url = f"https://127.0.0.1:{endpoint.port}/"
            vnc_port = free_port()
            proc = start_engine(
                engine,
                os.environ["DISPLAY"],
                vnc_port,
                ["-FileDropEndpoint", f"samehost {endpoint_url} {token}"],
                tmp / "engine.log",
            )
            try:
                wait_for_port(vnc_port, proc)
                print(f"PASS engine listening with FileDropEndpoint on {vnc_port}")

                client = DraftClient("127.0.0.1", vnc_port)
                client.connect()
                url, got_token, flags = client.read_endpoint()
                assert url == endpoint_url, f"unexpected URL {url!r}"
                assert got_token == token, "token mismatch"
                assert flags & 1, "SameHost flag expected"
                print("PASS draft client receives DesktopEndpoint announcement")

                source = tmp / "hello.txt"
                source.write_bytes(b"hello from the patched engine\n")
                response = client.send_offers([entry_for_path(source)])
                entry = response["files"][0]
                assert entry["result"] == "accept", entry
                client.upload_tus(source, entry["upload"]["url"])
                assert (target / "hello.txt").read_bytes() == source.read_bytes()
                print("PASS draft client uploads through patched engine")
                client.close()
            finally:
                stop_engine(proc)

            # A client that does not declare the encoding gets no announcement.
            vnc_port2 = free_port()
            proc2 = start_engine(
                engine,
                os.environ["DISPLAY"],
                vnc_port2,
                [],
                tmp / "engine2.log",
            )
            try:
                wait_for_port(vnc_port2, proc2)
                silent = DraftClient("127.0.0.1", vnc_port2)
                silent.connect(declare_endpoint=False)
                assert silent.read_endpoint(timeout=1.5) is None
                print("PASS client without the encoding gets no announcement")
                silent.close()
            finally:
                stop_engine(proc2)
        finally:
            endpoint.stop()

        test_headless_app_filedrop_e2e(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())