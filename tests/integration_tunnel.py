#!/usr/bin/env python3
"""Linux integration test: real rathole tunnel + real x0vncserver + real vncviewer.

Proves the end-to-end remote access path: the app's tunnel client (via
TunnelProcess) forwards to x0vncserver through a real rathole server half on
the "VPS" side (loopback in the container), a prebuilt vncviewer connects to
the public port through the tunnel with the normal TLSVnc master password,
auth is still enforced, and the client reconnects when the server half dies
and comes back.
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

from app import tunnel as tunnel_mod  # noqa: E402
from app.config import ConfigStore  # noqa: E402
from app.engine import ServerEngine, detect_session  # noqa: E402
from app.filedrop.endpoint import FileDropEndpoint  # noqa: E402
from app.network import port_available  # noqa: E402
from tests.draft_client import DraftClient, entry_for_path  # noqa: E402


def free_port(preferred: int) -> int:
    port = preferred
    while not port_available(port):
        port += 1
        if port > 65535:
            raise RuntimeError("no free port found")
    return port


def run_viewer(port: int, password_file: Path, mode: str) -> str:
    """mode: "connected" | "auth_failed" | "unreachable"."""
    cmd = [
        "vncviewer",
        "-passwd",
        str(password_file),
        "-SecurityTypes",
        "TLSVnc",
        f"127.0.0.1:{port}",
    ]
    print("Running viewer:", " ".join(cmd), flush=True)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(5)
    proc.terminate()
    try:
        out, _ = proc.communicate(timeout=6)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
    print(out)
    lowered = out.lower()
    connected = "connected to host" in lowered
    auth_failed = "authentication failure" in lowered
    if mode == "connected":
        if not connected or auth_failed:
            raise AssertionError(f"Expected successful connection to 127.0.0.1:{port}")
    elif mode == "auth_failed":
        if not (connected and auth_failed):
            raise AssertionError(f"Expected auth failure for 127.0.0.1:{port}")
    elif mode == "unreachable":
        if connected:
            raise AssertionError(f"Expected unreachable 127.0.0.1:{port}")
    else:
        raise ValueError(f"unknown mode: {mode}")
    return out


def wait_until_port(port: int, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not port_available(port):
            return
        time.sleep(0.2)
    raise AssertionError(f"port {port} did not open within {timeout}s")


def port_open(port: int, timeout: float = 2.0) -> bool:
    with socket.socket() as sock:
        sock.settimeout(timeout)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    os.environ.setdefault("DISPLAY", ":99")
    os.environ["XDG_SESSION_TYPE"] = "x11"
    print("Session:", detect_session(), flush=True)
    rathole = shutil.which("rathole")
    assert rathole, "rathole binary not found in test image"
    assert os.environ.get("FREEVNC_BUNDLED") == "1", "integration tests require compiled engines"

    tmp = Path(tempfile.mkdtemp(prefix="freevnc-it-tunnel-"))
    store = ConfigStore(tmp / "cfg")
    store.set("port", 5912)
    store.save()
    store.set_master_password("TestPass")
    assert store.master_auth_scheme() == "vnc"

    fd_port = free_port(5902)
    fd_file_port = free_port(5992)
    fd_target = tmp / "filedrop-inbox"
    fd_target.mkdir()
    fd_token = "tunnel-fd-token"
    store.save_filedrop(
        {
            "enabled": True,
            "port": fd_port,
            "target_dir": str(fd_target),
            "policy": "auto",
            "token": fd_token,
        }
    )
    store.ensure_filedrop_cert()
    endpoint = FileDropEndpoint(
        {
            "port": fd_port,
            "bind_host": "127.0.0.1",
            "target_dir": str(fd_target),
            "policy": "auto",
            "token": fd_token,
            "cert_path": str(store.tls_dir / "filedrop-cert.pem"),
            "key_path": str(store.tls_dir / "filedrop-key.pem"),
        }
    )
    endpoint.start()
    print(f"PASS local file-drop endpoint listening on {fd_port}", flush=True)

    control_port = free_port(2333)
    public_port = free_port(5991)
    vnc_port = 5912

    cfg = tunnel_mod.TunnelConfig(
        enabled=True,
        server_host="127.0.0.1",
        server_port=control_port,
        public_port=public_port,
        transport="noise",
        vnc_port=vnc_port,
        file_port=fd_file_port,
    )
    cfg.ensure_keys(rathole)
    filedrop_cfg = {
        "enabled": True,
        "port": fd_port,
        "target_dir": str(fd_target),
        "policy": "auto",
        "token": fd_token,
    }
    client_path, server_path = tunnel_mod.write_tunnel_configs(
        cfg, tmp / "tunnel", filedrop_cfg
    )

    eng = ServerEngine(store)
    port = eng.start()
    assert port == vnc_port, port
    print(f"PASS x0vncserver listening on {vnc_port}", flush=True)

    server_log = open(tmp / "rathole-server.log", "wb")
    server_proc = subprocess.Popen(
        [rathole, "--server", str(server_path)],
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    tunnel_proc = tunnel_mod.TunnelProcess(tmp / "cfg")
    try:
        tunnel_proc.start(cfg, client_path)
        # rathole may open the service port once the client is attached.
        wait_until_port(public_port, timeout=20)
        print("PASS rathole client started through tunnel", flush=True)

        out = run_viewer(public_port, store.password_file, mode="connected")
        assert "VeNCrypt" in out and "TLSVnc" in out, "TLSVnc handshake expected through tunnel"
        print("PASS prebuilt vncviewer connects through tunnel (TLSVnc)", flush=True)

        # Auth must still be enforced end-to-end through the tunnel.
        wrong = tmp / "wrong.passwd"
        subprocess.run(
            ["vncpasswd", "-f"],
            input=b"WrongPass8",
            check=True,
            stdout=wrong.open("wb"),
        )
        run_viewer(public_port, wrong, mode="auth_failed")
        print("PASS wrong master password rejected through tunnel", flush=True)

        # Reconnect: kill the rathole server half, wait, restart it, verify
        # the client reconnects without touching the tunnel client.
        server_proc.terminate()
        server_proc.wait(timeout=5)
        time.sleep(3)
        run_viewer(public_port, store.password_file, mode="unreachable")
        print("PASS tunnel fails while rathole server is down", flush=True)
        server_proc = subprocess.Popen(
            [rathole, "--server", str(server_path)],
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
        wait_until_port(public_port, timeout=15)
        out = run_viewer(public_port, store.password_file, mode="connected")
        assert "TLSVnc" in out
        print("PASS tunnel client auto-reconnected after server restart", flush=True)

        # Tunnel up but VNC engine stopped: the tunnel stays connected and the
        # public port still accepts TCP, but forwarding fails at the VNC layer;
        # starting the engine again recovers without touching the tunnel.
        eng.stop()
        time.sleep(1)
        assert tunnel_proc.is_running(), "tunnel must stay running while VNC engine is down"
        assert port_open(public_port), "public port must stay open while engine is down"
        eng.start()
        wait_until_port(vnc_port, timeout=10)
        run_viewer(public_port, store.password_file, mode="connected")
        print("PASS tunnel stays up with engine down and recovers after restart", flush=True)

        # File drop through the tunnel: upload via the public file port.
        source = tmp / "tunnel-filedrop.txt"
        source.write_bytes(b"through the tunnel file service\n")
        client = DraftClient("127.0.0.1", 1)
        client.endpoint_url = f"https://127.0.0.1:{fd_file_port}/"
        client.token = fd_token
        response = client.send_offers([entry_for_path(source)])
        entry = response["files"][0]
        assert entry["result"] == "accept", entry
        client.upload_tus(source, entry["upload"]["url"])
        assert (fd_target / "tunnel-filedrop.txt").read_bytes() == source.read_bytes()
        print("PASS file drop uploads through the tunnel public URL", flush=True)
    finally:
        endpoint.stop()
        tunnel_proc.stop()
        server_proc.terminate()
        try:
            server_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server_proc.kill()
        server_log.close()
        eng.stop()
    time.sleep(0.5)
    assert port_available(vnc_port), "VNC port should be free after stop"
    assert port_available(public_port), "public port should be free after stop"
    print("PASS tunnel/VM processes stopped and ports released", flush=True)
    print("LOG TAIL:\n" + tunnel_proc.tail_log(30), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
