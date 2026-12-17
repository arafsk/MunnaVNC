"""Network helpers: local IPv4 discovery, free port selection, client count, monitors."""

from __future__ import annotations

import re
import socket
import subprocess
from pathlib import Path

from .paths import clean_subprocess_env


def list_local_ipv4() -> list[str]:
    """Return non-loopback global IPv4 addresses, best effort."""
    addresses: list[str] = []
    try:
        out = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "scope", "global"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            env=clean_subprocess_env(),
        ).stdout
        for match in re.finditer(r"inet\s+(\d+(?:\.\d+){3})", out):
            ip = match.group(1)
            if ip not in addresses:
                addresses.append(ip)
    except (OSError, subprocess.SubprocessError):
        pass
    if not addresses:
        try:
            out = subprocess.run(
                ["hostname", "-I"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
                env=clean_subprocess_env(),
            ).stdout
            for token in out.split():
                if re.match(r"^\d+(?:\.\d+){3}$", token) and not token.startswith("127."):
                    if token not in addresses:
                        addresses.append(token)
        except (OSError, subprocess.SubprocessError):
            pass
    if not addresses:
        try:
            ip = socket.gethostbyname(socket.gethostname())
            if ip and not ip.startswith("127."):
                addresses.append(ip)
        except OSError:
            pass
    return addresses


def primary_address() -> str:
    ips = list_local_ipv4()
    return ips[0] if ips else "127.0.0.1"


def port_available(port: int, host: str = "0.0.0.0") -> bool:
    if not (1 <= int(port) <= 65535):
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def find_free_port(
    start: int = 5900,
    end: int = 5999,
    exclude: set[int] | None = None,
    host: str = "0.0.0.0",
) -> int:
    excluded = exclude or set()
    for port in range(max(1, int(start)), min(65535, int(end)) + 1):
        if port in excluded:
            continue
        if port_available(port, host=host):
            return port
    raise RuntimeError(f"No free TCP port found between {start} and {end}.")


def connection_string(host: str, port: int) -> str:
    return f"{host}:{int(port)}"


def count_established_clients(port: int) -> int:
    """Count established inbound TCP sockets whose local port matches `port`."""
    count = 0
    for proc_file in ("/proc/net/tcp", "/proc/net/tcp6"):
        path = Path(proc_file)
        if not path.is_file():
            continue
        try:
            lines = path.read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if len(fields) < 4:
                continue
            local, remote, state = fields[1], fields[2], fields[3]
            if state != "01":
                continue
            try:
                local_port = int(local.rsplit(":", 1)[1], 16)
            except (IndexError, ValueError):
                continue
            if local_port == int(port):
                count += 1
    return count


def list_monitors(display: str | None = None) -> list[str]:
    env = clean_subprocess_env({"DISPLAY": display} if display else None)
    try:
        proc = subprocess.run(
            ["xrandr", "--listmonitors"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    lines = [line.strip() for line in proc.stdout.splitlines()[1:] if line.strip()]
    return lines
