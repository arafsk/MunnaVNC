"""rathole tunnel configuration generation and process management.

The app runs the rathole *client* half (outbound dial to the user's VPS
server half) and generates the copy-pasteable `server.toml` + systemd unit
for the VPS. Tunnel transport carries raw TCP; VNC TLS stays end-to-end.
"""

from __future__ import annotations

import base64
import os
import secrets
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .paths import clean_subprocess_env, find_binary

SERVICE_NAME = "freevnc"
FILE_SERVICE_NAME = "file-drop"
DEFAULT_FILE_PORT = 5902
NOISE_PATTERN = "Noise_NK_25519_ChaChaPoly_BLAKE2s"
DEFAULT_CONTROL_PORT = 2333
DEFAULT_PUBLIC_PORT = 5901
DEFAULT_TRANSPORT = "noise"


def generate_token() -> str:
    """Generate a 32-byte urlsafe token for the rathole service."""
    return secrets.token_urlsafe(32)


def generate_noise_keypair(binary: str | None = None) -> tuple[str, str]:
    """Return (private_key, public_key) base64-encoded via `rathole --genkey`.

    rathole generates real X25519 pairs; the server keeps the private key and
    the client pins the matching public key (Noise_NK authenticates the server).
    """
    exe = binary or rathole_binary()
    if not exe:
        raise RuntimeError(
            "rathole not found. The tunnel needs rathole (bundled AppImage or installed binary) "
            "to generate its Noise keypair."
        )
    try:
        proc = subprocess.run(
            [exe, "--genkey"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=clean_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"rathole --genkey failed: {exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"rathole --genkey failed: {proc.stderr.strip()[:300]}")
    private = _parse_key_output(proc.stdout, "Private Key")
    public = _parse_key_output(proc.stdout, "Public Key")
    if not private or not public:
        raise RuntimeError("rathole --genkey output was not understood")
    return private, public


def _parse_key_output(output: str, label: str) -> str | None:
    lines = [line.strip() for line in output.splitlines()]
    for idx, line in enumerate(lines):
        if line.lower().startswith(label.lower()):
            for candidate in lines[idx + 1:]:
                if candidate and not candidate.startswith(("Private", "Public")):
                    return candidate
            return None
    return None


@dataclass
class TunnelConfig:
    enabled: bool = False
    server_host: str = ""  # VPS address (IP or hostname) for the rathole server
    server_port: int = DEFAULT_CONTROL_PORT  # rathole server control port
    public_port: int = DEFAULT_PUBLIC_PORT  # port exposed by the rathole server
    transport: str = DEFAULT_TRANSPORT  # "noise" | "tcp"
    token: str = ""
    server_private_key: str | None = None  # base64; exported in server.toml
    server_public_key: str | None = None  # base64; pinned by the client
    vnc_port: int = 5900
    file_port: int = 0  # public port for the file-drop service (0 = 5902 default)
    auto_start: bool = True

    def ensure_keys(self, binary: str | None = None) -> None:
        """Create token/keypair if missing (idempotent; needs rathole for noise keys)."""
        if not self.token:
            self.token = generate_token()
        if self.transport == "noise":
            if not self.server_private_key or not self.server_public_key:
                self.server_private_key, self.server_public_key = generate_noise_keypair(binary)


def build_client_config(cfg: TunnelConfig, filedrop: dict | None = None) -> str:
    """Render the client-side TOML (app machine). Contains no server private key."""
    if cfg.transport == "noise":
        if not cfg.server_public_key:
            raise ValueError(
                "Noise transport requires the server's public key; call TunnelConfig.ensure_keys() first."
            )
        transport = (
            "[client.transport]\n"
            'type = "noise"\n'
            "\n"
            "[client.transport.noise]\n"
            f'pattern = "{NOISE_PATTERN}"\n'
            f'remote_public_key = "{cfg.server_public_key}"\n'
        )
    else:
        transport = '[client.transport]\ntype = "tcp"\n'
    lines = [
        "[client]",
        f'remote_addr = "{cfg.server_host}:{cfg.server_port}"',
        "retry_interval = 1",
        "",
        transport.rstrip("\n"),
        "",
        f"[client.services.{SERVICE_NAME}]",
        'type = "tcp"',
        f'token = "{cfg.token}"',
        f'local_addr = "127.0.0.1:{cfg.vnc_port}"',
        "",
    ]
    if filedrop and filedrop.get("enabled") and filedrop.get("token"):
        lines.extend(
            [
                "",
                f"[client.services.{FILE_SERVICE_NAME}]",
                'type = "tcp"',
                f'token = "{cfg.token}"',
                f'local_addr = "127.0.0.1:{filedrop["port"]}"',
            ]
        )
    return "\n".join(lines)


def build_server_config(cfg: TunnelConfig, filedrop: dict | None = None) -> str:
    """Render the VPS-side TOML (user copies this to their server)."""
    if cfg.transport == "noise":
        if not cfg.server_private_key:
            raise ValueError(
                "Noise transport requires the server's private key; call TunnelConfig.ensure_keys() first."
            )
        transport = (
            "[server.transport]\n"
            'type = "noise"\n'
            "\n"
            "[server.transport.noise]\n"
            f'pattern = "{NOISE_PATTERN}"\n'
            f'local_private_key = "{cfg.server_private_key}"\n'
        )
    else:
        transport = '[server.transport]\ntype = "tcp"\n'
    lines = [
        "[server]",
        f'bind_addr = "0.0.0.0:{cfg.server_port}"',
        "",
        transport.rstrip("\n"),
        "",
        f"[server.services.{SERVICE_NAME}]",
        'type = "tcp"',
        f'token = "{cfg.token}"',
        f'bind_addr = "0.0.0.0:{cfg.public_port}"',
        "",
    ]
    if filedrop and filedrop.get("enabled") and filedrop.get("token"):
        lines.extend(
            [
                "",
                f"[server.services.{FILE_SERVICE_NAME}]",
                'type = "tcp"',
                f'token = "{cfg.token}"',
                f'bind_addr = "0.0.0.0:{cfg.file_port or DEFAULT_FILE_PORT}"',
            ]
        )
    return "\n".join(lines)


def build_systemd_unit(cfg: TunnelConfig) -> str:
    """Render a systemd unit for the rathole server on the VPS."""
    return (
        "[Unit]\n"
        "Description=FreeVNC rathole server\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        "ExecStart=/usr/local/bin/rathole /etc/freevnc-server/server.toml\n"
        "Restart=always\n"
        "RestartSec=3\n"
        "User=root\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def write_tunnel_configs(
    cfg: TunnelConfig,
    directory: str | Path,
    filedrop: dict | None = None,
) -> tuple[Path, Path]:
    """Write client.toml and server.toml into `directory`; returns their paths."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    client_path = directory / "client.toml"
    server_path = directory / "server.toml"
    client_path.write_text(build_client_config(cfg, filedrop), encoding="utf-8")
    server_path.write_text(build_server_config(cfg, filedrop), encoding="utf-8")
    try:
        os.chmod(client_path, 0o600)
        os.chmod(server_path, 0o600)
    except OSError:
        pass
    return client_path, server_path


def rathole_binary() -> str | None:
    """Locate the bundled/system rathole binary."""
    return find_binary("rathole")


class TunnelProcess:
    """Manages the rathole client child process (start/stop/status/log)."""

    def __init__(
        self,
        config_dir: str | Path,
        on_log: Callable[[str], None] | None = None,
    ):
        self.config_dir = Path(config_dir)
        self.config_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.config_dir, 0o700)
        except OSError:
            pass
        self.log_file = self.config_dir / "tunnel.log"
        self._proc: subprocess.Popen[bytes] | None = None
        self._on_log = on_log
        self._started_at: float | None = None
        self.last_error: str | None = None

    def log(self, message: str) -> None:
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
        try:
            with self.log_file.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass
        if self._on_log:
            try:
                self._on_log(line)
            except Exception:
                pass

    def tail_log(self, lines: int = 200) -> str:
        if not self.log_file.is_file():
            return ""
        try:
            content = self.log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        return "\n".join(content[-lines:])

    def clear_log(self) -> None:
        if self.is_running():
            return
        try:
            self.log_file.write_text("", encoding="utf-8")
        except OSError:
            pass

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def pid(self) -> int | None:
        return self._proc.pid if self.is_running() and self._proc else None

    def uptime_seconds(self) -> int:
        if not self.is_running() or self._started_at is None:
            return 0
        return int(time.time() - self._started_at)

    def start(self, cfg: TunnelConfig, client_config_path: str | Path) -> int:
        if self.is_running():
            return int(self.pid() or 0)
        binary = rathole_binary()
        if not binary:
            self.last_error = "rathole not found. Use the bundled AppImage or install rathole."
            self.log("ERROR: " + self.last_error)
            raise RuntimeError(self.last_error)
        cmd = [binary, str(client_config_path)]
        self.log("Starting rathole client: " + " ".join(cmd))
        try:
            log_handle = self.log_file.open("ab")
        except OSError as exc:
            self.last_error = f"Cannot open tunnel log: {exc}"
            raise RuntimeError(self.last_error) from exc
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
                env=clean_subprocess_env(),
            )
        except OSError as exc:
            self._proc = None
            self.last_error = f"Failed to launch rathole: {exc}"
            raise RuntimeError(self.last_error) from exc
        finally:
            log_handle.close()

        self._started_at = time.time()
        time.sleep(0.7)
        if self._proc.poll() is not None:
            tail = self.tail_log(12)
            self._proc = None
            self.last_error = f"rathole exited during startup.\n{tail}"
            self.log("ERROR: " + self.last_error.replace("\n", " | "))
            raise RuntimeError(self.last_error)
        self.last_error = None
        self.log(f"Tunnel client started (pid {self.pid()}).")
        return int(self.pid() or 0)

    def stop(self) -> None:
        proc = self._proc
        if proc is None:
            return
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                try:
                    proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    try:
                        proc.kill()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        self._proc = None
        self._started_at = None
        self.log("Tunnel stopped.")

    def reload_if_running(self) -> None:
        if self.is_running():
            self.stop()
            # Restart is the caller's job with the new config path; see UI.
            self.last_error = "Tunnel config changed; restart the tunnel."

    def status(self) -> str:
        if self.is_running():
            return "running"
        if self.last_error:
            return "error"
        return "stopped"


__all__ = [
    "SERVICE_NAME",
    "FILE_SERVICE_NAME",
    "DEFAULT_CONTROL_PORT",
    "DEFAULT_PUBLIC_PORT",
    "DEFAULT_FILE_PORT",
    "TunnelConfig",
    "TunnelProcess",
    "build_client_config",
    "build_server_config",
    "build_systemd_unit",
    "generate_noise_keypair",
    "generate_token",
    "rathole_binary",
    "write_tunnel_configs",
]
