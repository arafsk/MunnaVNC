"""TigerVNC x0vncserver process management and session detection."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .auth import AuthError, current_username, detect_pam_service
from .config import ConfigStore
from .network import find_free_port, port_available
from .paths import clean_subprocess_env, find_binary


class EngineError(RuntimeError):
    pass


@dataclass
class SessionInfo:
    session_type: str  # "x11" | "wayland" | "none"
    display: str
    supported: bool
    message: str


def detect_session() -> SessionInfo:
    """Detect the graphical session and whether x0vncserver can capture it."""
    display = (os.environ.get("DISPLAY") or "").strip()
    session_env = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    wayland_display = (os.environ.get("WAYLAND_DISPLAY") or "").strip()
    force_x11 = os.environ.get("FREEVNC_FORCE_X11") == "1"

    is_wayland = (session_env == "wayland") or (bool(wayland_display) and not force_x11)
    if is_wayland:
        return SessionInfo(
            session_type="wayland",
            display=display,
            supported=False,
            message=(
                "Wayland session detected. The X11 capture backend cannot reliably capture "
                "a full Wayland desktop; the Wayland backend is Coming Soon. Log into an X11 "
                "session or set FREEVNC_FORCE_X11=1 for XWayland testing."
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
    """Starts/stops TigerVNC x0vncserver and prepares local TLS/password artifacts."""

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
        x0vncserver = find_binary("x0vncserver")
        if not x0vncserver:
            raise EngineError(
                "x0vncserver not found. Install tigervnc-scraping-server or use the bundled AppImage."
            )
        if not self.password_file.is_file() or self.password_file.stat().st_size != 8:
            self.config.ensure_master_password()
        key, cert = self.key_path, self.cert_path
        port = int(self.config.get("port", 5900))
        cmd = [
            x0vncserver,
            "-display",
            session.display,
            "-rfbport",
            str(port),
            "-desktop",
            self.config.effective_desktop_name(),
            "-X509Key",
            str(key),
            "-X509Cert",
            str(cert),
            "-PasswordFile",
            str(self.password_file),
        ]
        # The system x0vncserver wrapper needs -fg/-verbose; the bundled
        # wrapper launches X0tigervnc directly (foreground) and rejects them.
        if os.environ.get("FREEVNC_BUNDLED") != "1":
            cmd.extend(["-fg", "-verbose"])
        auth_mode = self.config.get("auth_mode", "master")
        if auth_mode == "system":
            pam_service = detect_pam_service()
            if not pam_service:
                raise EngineError(
                    "No PAM service found (looked for /etc/pam.d/{tigervnc,vnc,login,system-auth}). "
                    "Install TigerVNC's PAM file or use master-password authentication."
                )
            username = current_username()
            cmd.extend(
                [
                    "-SecurityTypes",
                    "TLSPlain,TLSVnc",
                    "-PAMService",
                    pam_service,
                    "-PlainUsers",
                    username,
                ]
            )
        else:
            cmd.extend(["-SecurityTypes", "TLSVnc"])
        return cmd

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
            raise EngineError(session.message)

        try:
            self.config.ensure_master_password()
        except AuthError as exc:
            self.last_error = str(exc)
            raise EngineError(str(exc)) from exc
        self.prepare_tls()

        configured_port = int(self.config.get("port", 5900))
        if not port_available(configured_port):
            try:
                new_port = find_free_port(configured_port, min(configured_port + 99, 65535))
            except RuntimeError as exc:
                self.last_error = str(exc)
                raise EngineError(str(exc)) from exc
            self.log(f"Port {configured_port} is in use; switching to {new_port}.")
            self.config.set("port", new_port)

        cmd = self.build_command(session)
        self.log("Starting TigerVNC engine: " + " ".join(cmd))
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
                env=clean_subprocess_env(),
            )
        except OSError as exc:
            self.last_error = f"Failed to launch x0vncserver: {exc}"
            raise EngineError(self.last_error) from exc
        finally:
            log_handle.close()

        self._started_at = time.time()
        time.sleep(0.7)
        if self._proc.poll() is not None:
            tail = self.tail_log(12)
            self._proc = None
            self.last_error = f"x0vncserver exited during startup.\n{tail}"
            self.log("ERROR: " + self.last_error.replace("\n", " | "))
            raise EngineError(self.last_error)
        self.last_error = None
        self.log(f"Server started on port {self.config.get('port')} ({self.config.get('auth_mode')} auth).")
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

    def reload_if_running(self) -> None:
        if self.is_running():
            self.stop()
            self.start()

    def kill_orphans(self) -> None:
        """Best-effort cleanup of x0vncserver processes for this user/display."""
        try:
            subprocess.run(
                ["pkill", "-u", str(os.getuid()), "-f", "x0vncserver.*-rfbport"],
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
            "x0vncserver": find_binary("x0vncserver"),
            "vncpasswd": find_binary("vncpasswd"),
            "openssl": find_binary("openssl"),
            "pam_service": detect_pam_service(),
            "openssl_missing": find_binary("openssl") is None,
        }
