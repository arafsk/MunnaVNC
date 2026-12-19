"""TigerVNC server process management and X11/Wayland session detection."""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import audit
from .auth import (
    AuthError,
    current_username,
    detect_pam_service,
    long_master_passwords_supported,
)
from .config import ConfigStore
from .network import find_free_port, port_available
from .paths import clean_subprocess_env, find_binary

BLACKLIST_THRESHOLD = 5
BLACKLIST_TIMEOUT = 30


class EngineError(RuntimeError):
    pass


def certificate_fingerprint(cert_path: Path) -> str:
    """Return the SHA-256 fingerprint of a PEM certificate (colon-separated), or ''."""
    try:
        text = cert_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    begin = "-----BEGIN CERTIFICATE-----"
    end = "-----END CERTIFICATE-----"
    start = text.find(begin)
    stop = text.find(end)
    if start == -1 or stop == -1 or stop <= start:
        return ""
    encoded = "".join(text[start + len(begin):stop].split())
    try:
        der = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        return ""
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


@dataclass
class SessionInfo:
    session_type: str  # "x11" | "wayland" | "none"
    display: str
    supported: bool
    message: str


def detect_session() -> SessionInfo:
    """Detect the graphical session and whether a TigerVNC backend can capture it."""
    display = (os.environ.get("DISPLAY") or "").strip()
    session_env = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    wayland_display = (os.environ.get("WAYLAND_DISPLAY") or "").strip()
    force_x11 = os.environ.get("FREEVNC_FORCE_X11") == "1"

    is_wayland = (not force_x11) and (
        (session_env == "wayland") or bool(wayland_display)
    )
    if is_wayland:
        w0vncserver = find_binary("w0vncserver")
        if not w0vncserver:
            return SessionInfo(
                session_type="wayland",
                display=wayland_display or display,
                supported=False,
                message=(
                    "Wayland session detected, but w0vncserver is not available. Use the bundled "
                    "AppImage (TigerVNC 1.16.2 Wayland server) or install a TigerVNC package that "
                    "provides w0vncserver. Set FREEVNC_FORCE_X11=1 for XWayland testing."
                ),
            )
        return SessionInfo(
            session_type="wayland",
            display=wayland_display or display,
            supported=True,
            message=(
                "Wayland session detected (TigerVNC w0vncserver backend). On GNOME/KDE the local "
                "user must approve the desktop screen-sharing prompt when the first VNC viewer "
                "connects; wlroots compositors use native capture and input."
            ),
        )

    if not display:
        xdir = Path("/tmp/.X11-unix")
        if xdir.is_dir():
            sockets = sorted(xdir.glob("X*"))
            if sockets:
                display = ":" + sockets[0].name[1:]

    if not display:
        return SessionInfo(
            session_type="none",
            display="",
            supported=False,
            message="No X11 display found. Start FreeVNC inside a graphical X11 session.",
        )

    return SessionInfo(
        session_type="x11",
        display=display,
        supported=True,
        message=f"X11 display {display} detected.",
    )


class ServerEngine:
    """Starts/stops TigerVNC (x0vncserver/w0vncserver) and prepares TLS/password artifacts."""

    def __init__(self, config: ConfigStore, on_log: Callable[[str], None] | None = None):
        self.config = config
        self._proc: subprocess.Popen[bytes] | None = None
        self._on_log = on_log
        self._started_at: float | None = None
        self.last_error: str | None = None

    # ---------- paths ----------
    @property
    def key_path(self) -> Path:
        return self.config.tls_dir / "key.pem"

    @property
    def cert_path(self) -> Path:
        return self.config.tls_dir / "cert.pem"

    @property
    def password_file(self) -> Path:
        return self.config.password_file

    @property
    def log_file(self) -> Path:
        return self.config.log_file

    # ---------- logging ----------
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

    # ---------- TLS ----------
    def prepare_tls(self) -> tuple[Path, Path]:
        tls_dir = self.config.tls_dir
        tls_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(tls_dir, 0o700)
        except OSError:
            pass
        if self.key_path.is_file() and self.cert_path.is_file():
            return self.key_path, self.cert_path
        openssl = find_binary("openssl")
        if not openssl:
            raise EngineError("openssl not found. Install openssl or bundle it in the AppImage.")
        cmd = [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-sha256",
            "-nodes",
            "-keyout",
            str(self.key_path),
            "-out",
            str(self.cert_path),
            "-days",
            "3650",
            "-subj",
            "/CN=FreeVNC Server",
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
                env=clean_subprocess_env(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise EngineError(f"Failed to generate TLS certificate: {exc}") from exc
        if proc.returncode != 0 or not self.key_path.is_file() or not self.cert_path.is_file():
            detail = proc.stderr.decode("utf-8", "replace").strip()[-500:]
            raise EngineError(f"openssl failed to generate TLS certificate: {detail}")
        try:
            os.chmod(self.key_path, 0o600)
            os.chmod(self.cert_path, 0o644)
        except OSError:
            pass
        self.log("Generated local self-signed TLS certificate.")
        return self.key_path, self.cert_path

    # ---------- command ----------
    def build_command(self, session: SessionInfo | None = None) -> list[str]:
        session = session or detect_session()
        if not session.supported:
            raise EngineError(session.message)
        is_wayland = session.session_type == "wayland"
        if is_wayland:
            server_bin = find_binary("w0vncserver")
            if not server_bin:
                raise EngineError(
                    "w0vncserver not found. Use the bundled AppImage (TigerVNC 1.16.2 Wayland "
                    "server) or install a TigerVNC package that provides w0vncserver."
                )
        else:
            server_bin = find_binary("x0vncserver")
            if not server_bin:
                raise EngineError(
                    "x0vncserver not found. Install tigervnc-scraping-server or use the bundled AppImage."
                )
        self.config.ensure_master_password()
        scheme = self.config.master_auth_scheme()
        if scheme == "hash" and not long_master_passwords_supported():
            raise EngineError(
                "The master password is longer than 8 characters, which requires the bundled "
                "AppImage (patched TigerVNC engine). Use a password of up to 8 characters "
                "or run the AppImage."
            )
        key, cert = self.key_path, self.cert_path
        port = int(self.config.get("port", 5900))
        cmd = [server_bin]
        if not is_wayland:
            cmd.extend(["-display", session.display])
        cmd.extend(
            [
                "-rfbport",
                str(port),
                "-desktop",
                self.config.effective_desktop_name(),
                "-X509Key",
                str(key),
                "-X509Cert",
                str(cert),
            ]
        )
        # The system x0vncserver wrapper needs -fg/-verbose; the bundled
        # wrapper launches the compiled x0vncserver directly (foreground) and
        # rejects them. w0vncserver takes neither flag.
        if not is_wayland and os.environ.get("FREEVNC_BUNDLED") != "1":
            cmd.extend(["-fg", "-verbose"])
        listen_mode = str(self.config.get("listen_mode", "lan") or "lan")
        if listen_mode == "localhost":
            cmd.extend(["-interface", "127.0.0.1"])
        auth_mode = self.config.get("auth_mode", "master")
        if auth_mode == "system":
            pam_service = detect_pam_service()
            if not pam_service:
                raise EngineError(
                    "No PAM service found (looked for /etc/pam.d/{tigervnc,vnc,login,system-auth}). "
                    "Install TigerVNC's PAM file or use master-password authentication."
                )
            username = current_username()
            security = "TLSPlain,TLSVnc" if scheme == "vnc" else "TLSPlain"
            plain_users = username if scheme == "vnc" else f"{username},master"
            cmd.extend(
                [
                    "-SecurityTypes",
                    security,
                    "-PAMService",
                    pam_service,
                    "-PlainUsers",
                    plain_users,
                ]
            )
            if scheme == "vnc":
                cmd.extend(["-PasswordFile", str(self.password_file)])
        else:
            if scheme == "hash":
                cmd.extend(["-SecurityTypes", "TLSPlain", "-PlainUsers", "master"])
            else:
                cmd.extend(
                    [
                        "-SecurityTypes",
                        "TLSVnc",
                        "-PasswordFile",
                        str(self.password_file),
                    ]
                )
        filedrop = self.config.filedrop_config()
        if filedrop["enabled"] and filedrop["token"]:
            tunnel = self.config.tunnel_config()
            if tunnel.enabled and tunnel.file_port:
                # The tunnel exposes the file service on a public port: announce
                # that URL directly (no SameHost) so clients reach the VPS.
                endpoint_url = f"https://{tunnel.server_host}:{tunnel.file_port}/"
            else:
                endpoint_url = f"https://127.0.0.1:{filedrop['port']}/"
                endpoint_url = f"samehost {endpoint_url}"
            cmd.extend(["-FileDropEndpoint", f"{endpoint_url} {filedrop['token']}"])
        cmd.extend(
            [
                "-BlacklistThreshold",
                str(BLACKLIST_THRESHOLD),
                "-BlacklistTimeout",
                str(BLACKLIST_TIMEOUT),
            ]
        )
        return cmd

    def auth_environment(self) -> dict[str, str] | None:
        """Extra child environment needed by the patched TLSPlain master validator."""
        if self.config.master_auth_scheme() == "hash":
            return {"FREEVNC_MASTER_HASH_FILE": str(self.config.master_hash_file)}
        return None

    # ---------- lifecycle ----------
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def pid(self) -> int | None:
        return self._proc.pid if self.is_running() and self._proc else None

    def uptime_seconds(self) -> int:
        if not self.is_running() or self._started_at is None:
            return 0
        return int(time.time() - self._started_at)

    def start(self) -> int:
        if self.is_running():
            return int(self.config.get("port", 5900))
        session = detect_session()
        if not session.supported:
            self.last_error = session.message
            audit.record(self.config.dir, "server_start_failed", session.message)
            raise EngineError(session.message)

        try:
            self.config.ensure_master_password()
        except AuthError as exc:
            self.last_error = str(exc)
            audit.record(self.config.dir, "server_start_failed", str(exc))
            raise EngineError(str(exc)) from exc
        try:
            self.prepare_tls()
        except EngineError as exc:
            self.last_error = str(exc)
            audit.record(self.config.dir, "server_start_failed", str(exc))
            raise

        configured_port = int(self.config.get("port", 5900))
        listen_mode = str(self.config.get("listen_mode", "lan") or "lan")
        bind_host = "127.0.0.1" if listen_mode == "localhost" else "0.0.0.0"
        if not port_available(configured_port, host=bind_host):
            try:
                new_port = find_free_port(
                    configured_port, min(configured_port + 99, 65535), host=bind_host
                )
            except RuntimeError as exc:
                self.last_error = str(exc)
                audit.record(self.config.dir, "server_start_failed", str(exc))
                raise EngineError(str(exc)) from exc
            self.log(f"Port {configured_port} is in use; switching to {new_port}.")
            self.config.set("port", new_port)
            audit.record(self.config.dir, "port_changed", f"{configured_port} -> {new_port} (in use)")

        cmd = self.build_command(session)
        backend_name = Path(cmd[0]).name
        self.log(f"Starting TigerVNC engine ({session.session_type}): " + " ".join(cmd))
        try:
            log_handle = self.log_file.open("ab")
        except OSError as exc:
            self.last_error = f"Cannot open log file: {exc}"
            raise EngineError(self.last_error) from exc
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
                env=clean_subprocess_env(self.auth_environment()),
            )
        except OSError as exc:
            self.last_error = f"Failed to launch {backend_name}: {exc}"
            raise EngineError(self.last_error) from exc
        finally:
            log_handle.close()

        self._started_at = time.time()
        time.sleep(0.7)
        if self._proc.poll() is not None:
            tail = self.tail_log(12)
            self._proc = None
            self.last_error = f"{backend_name} exited during startup.\n{tail}"
            self.log("ERROR: " + self.last_error.replace("\n", " | "))
            audit.record(self.config.dir, "server_start_failed", f"{backend_name} exited during startup")
            raise EngineError(self.last_error)
        self.last_error = None
        self.log(f"Server started on port {self.config.get('port')} ({self.config.get('auth_mode')} auth).")
        audit.record(
            self.config.dir,
            "server_started",
            f"backend={session.session_type} port={self.config.get('port')} "
            f"auth={self.config.get('auth_mode')} listen={listen_mode}",
        )
        return int(self.config.get("port", 5900))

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
        self.log("Server stopped.")
        audit.record(
            self.config.dir,
            "server_stopped",
            f"port={self.config.get('port')}",
        )

    def reload_if_running(self) -> None:
        if self.is_running():
            self.stop()
            self.start()

    def kill_orphans(self) -> None:
        """Best-effort cleanup of TigerVNC server processes for this user."""
        for name in ("x0vncserver", "w0vncserver"):
            try:
                subprocess.run(
                    ["pkill", "-u", str(os.getuid()), "-f", f"{name}.*-rfbport"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=False,
                    env=clean_subprocess_env(),
                )
            except (OSError, subprocess.SubprocessError):
                pass

    # ---------- diagnostics ----------
    def client_count(self) -> int:
        from .network import count_established_clients

        return count_established_clients(int(self.config.get("port", 5900)))

    def diagnostics(self) -> dict[str, object]:
        return {
            "running": self.is_running(),
            "pid": self.pid(),
            "port": int(self.config.get("port", 5900)),
            "auth_mode": self.config.get("auth_mode", "master"),
            "master_auth_scheme": self.config.master_auth_scheme(),
            "master_in_keyring": bool(self.config.get("master_password_in_keyring", False)),
            "listen_mode": self.config.get("listen_mode", "lan"),
            "x0vncserver": find_binary("x0vncserver"),
            "w0vncserver": find_binary("w0vncserver"),
            "vncpasswd": find_binary("vncpasswd"),
            "openssl": find_binary("openssl"),
            "pam_service": detect_pam_service(),
            "openssl_missing": find_binary("openssl") is None,
        }
