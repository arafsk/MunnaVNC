"""Persistent user configuration and autostart entry management."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import APP_ID, APP_NAME
from .auth import (
    AuthError,
    generate_password,
    validate_master_password,
    write_vnc_password,
)
from .paths import autostart_file, config_dir

DEFAULTS: dict[str, Any] = {
    "port": 5900,
    "auth_mode": "master",  # "master" | "system"
    "master_password": None,
    "start_on_launch": False,
    "autostart": False,
    "desktop_name": "",
    "listen_mode": "lan",  # "lan" | "localhost"
    "first_run": True,
}


class ConfigStore:
    """Loads/saves config.json with 0600 permissions."""

    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory) if directory else config_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass
        self.path = self.dir / "config.json"
        self.password_file = self.dir / "passwd.vnc"
        self.log_file = self.dir / "server.log"
        self.audit_file = self.dir / "audit.log"
        self.tls_dir = self.dir / "tls"
        self.data: dict[str, Any] = dict(DEFAULTS)
        self.load()

    def load(self) -> dict[str, Any]:
        data = dict(DEFAULTS)
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data.update(loaded)
            except (OSError, json.JSONDecodeError):
                pass
        self.data = data
        return self.data

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.save()

    def ensure_master_password(self) -> str:
        """Ensure a master password + TigerVNC password file exist; returns password."""
        password = self.data.get("master_password")
        valid = isinstance(password, str) and 1 <= len(password) <= 8
        if not valid:
            password = generate_password()
            self.data["master_password"] = password
            self.save()
        if not self.password_file.is_file() or self.password_file.stat().st_size != 8:
            write_vnc_password(password, self.password_file)
        return password

    def set_master_password(self, password: str) -> None:
        validate_master_password(password)
        # Validate/write password file first so a failure leaves config untouched.
        write_vnc_password(password, self.password_file)
        self.data["master_password"] = password
        self.save()

    def mark_seen(self) -> None:
        if self.data.get("first_run"):
            self.data["first_run"] = False
            self.save()

    def reset(self) -> None:
        self.data = dict(DEFAULTS)
        for name in ("passwd.vnc", "server.log"):
            target = self.dir / name
            try:
                if target.exists():
                    target.unlink()
            except OSError:
                pass
        self.save()
        self.ensure_master_password()

    def effective_desktop_name(self) -> str:
        name = str(self.data.get("desktop_name") or "").strip()
        if name:
            return name
        host = os.uname().nodename if hasattr(os, "uname") else "linux"
        return f"{host} (FreeVNC)"


def set_autostart(enabled: bool) -> Path | None:
    """Create or remove the XDG autostart desktop entry; returns entry path if created."""
    desktop_file = autostart_file()
    if enabled:
        desktop_file.parent.mkdir(parents=True, exist_ok=True)
        appimage = os.environ.get("APPIMAGE")
        if appimage:
            exec_cmd = f'"{appimage}"'
        elif getattr(sys, "frozen", False):
            exec_cmd = f'"{sys.executable}"'
        else:
            project_root = Path(__file__).resolve().parent.parent
            exec_cmd = f'python3 -m app  # cwd={project_root}'
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={APP_NAME}\n"
            "Comment=Free Linux X11 VNC server\n"
            f"Exec={exec_cmd}\n"
            "X-GNOME-Autostart-enabled=true\n"
            "Terminal=false\n"
            "Categories=Network;RemoteAccess;\n"
        )
        desktop_file.write_text(content, encoding="utf-8")
        return desktop_file
    if desktop_file.exists():
        try:
            desktop_file.unlink()
        except OSError:
            pass
    return None


def autostart_enabled() -> bool:
    return autostart_file().is_file()
