"""Persistent user configuration and autostart entry management."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import APP_ID, APP_NAME, keyring
from .auth import (
    AuthError,
    MAX_VNC_PASSWORD_LEN,
    generate_password,
    long_master_passwords_supported,
    master_hash_file_valid,
    validate_master_password,
    vnc_password_file_valid,
    write_master_hash,
    write_vnc_password,
)
from .filedrop import cert as filedrop_cert
from .paths import autostart_file, config_dir
from .tunnel import (
    DEFAULT_CONTROL_PORT,
    DEFAULT_PUBLIC_PORT,
    DEFAULT_TRANSPORT,
    TunnelConfig,
)

DEFAULTS: dict[str, Any] = {
    "port": 5900,
    "auth_mode": "master",  # "master" | "system"
    "master_password": None,
    "master_auth_scheme": None,  # "vnc" (legacy <=8) | "hash" (TLSPlain long)
    "master_password_in_keyring": False,
    "start_on_launch": False,
    "autostart": False,
    "desktop_name": "",
    "listen_mode": "lan",  # "lan" | "localhost"
    "first_run": True,
}

FILEDROP_DEFAULT_PORT = 5902

_UNSET = object()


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
        self.master_hash_file = self.dir / "master.passwd"
        self.log_file = self.dir / "server.log"
        self.audit_file = self.dir / "audit.log"
        self.tls_dir = self.dir / "tls"
        self._keyring_password: Any = _UNSET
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

    def get_master_password(self) -> str | None:
        """Return the plaintext master password, trying the OS keyring if configured."""
        password = self.data.get("master_password")
        if isinstance(password, str) and password:
            return password
        if not self.data.get("master_password_in_keyring"):
            return None
        if self._keyring_password is _UNSET:
            self._keyring_password = keyring.lookup_password(self.dir)
        return self._keyring_password

    def master_auth_scheme(self) -> str:
        scheme = self.data.get("master_auth_scheme")
        if scheme in ("vnc", "hash"):
            return scheme
        password = self.get_master_password()
        if isinstance(password, str) and len(password) > MAX_VNC_PASSWORD_LEN:
            return "hash"
        return "vnc"

    def _store_master_secret(self, password: str) -> None:
        if keyring.store_password(self.dir, password):
            self.data["master_password"] = None
            self.data["master_password_in_keyring"] = True
        else:
            self.data["master_password"] = password
            self.data["master_password_in_keyring"] = False

    def ensure_master_password(self) -> str:
        """Ensure master password auth artifacts exist; returns password (or '' if locked)."""
        password = self.get_master_password()
        scheme = self.master_auth_scheme()
        if scheme == "hash":
            if password:
                if not master_hash_file_valid(self.master_hash_file):
                    write_master_hash(password, self.master_hash_file)
                return password
            if master_hash_file_valid(self.master_hash_file):
                return ""
            new_password = generate_password()
            self.set_master_password(new_password)
            return new_password

        # Legacy 8-character VncAuth scheme.
        if password:
            if len(password) > MAX_VNC_PASSWORD_LEN:
                # Migrate a legacy long plaintext password to the hash scheme.
                self.set_master_password(password)
                return password
            if not vnc_password_file_valid(self.password_file):
                write_vnc_password(password, self.password_file)
            return password
        if vnc_password_file_valid(self.password_file):
            return ""
        new_password = generate_password()
        self.set_master_password(new_password)
        return new_password

    def set_master_password(self, password: str) -> None:
        validate_master_password(password)
        if len(password) > MAX_VNC_PASSWORD_LEN and not long_master_passwords_supported():
            raise AuthError(
                "Master passwords longer than 8 characters require the bundled AppImage "
                "(patched TigerVNC engine)."
            )
        scheme = "hash" if len(password) > MAX_VNC_PASSWORD_LEN else "vnc"
        if scheme == "hash":
            write_master_hash(password, self.master_hash_file)
            try:
                if self.password_file.exists():
                    self.password_file.unlink()
            except OSError:
                pass
        else:
            write_vnc_password(password, self.password_file)
            try:
                if self.master_hash_file.exists():
                    self.master_hash_file.unlink()
            except OSError:
                pass
        self._keyring_password = _UNSET
        self._store_master_secret(password)
        self.data["master_auth_scheme"] = scheme
        self.save()

    def tunnel_config(self) -> TunnelConfig:
        """Return the tunnel configuration, with defaults when never configured."""
        raw = self.data.get("tunnel") or {}
        secrets = self.data.get("tunnel_secrets") or {}
        return TunnelConfig(
            enabled=bool(raw.get("enabled", False)),
            server_host=str(raw.get("server_host", "")),
            server_port=int(raw.get("server_port", DEFAULT_CONTROL_PORT)),
            public_port=int(raw.get("public_port", DEFAULT_PUBLIC_PORT)),
            transport=str(raw.get("transport", DEFAULT_TRANSPORT)),
            token=str(secrets.get("token", "")),
            server_private_key=secrets.get("server_private_key") or None,
            server_public_key=secrets.get("server_public_key") or None,
            vnc_port=int(self.data.get("port", 5900)),
            file_port=int(raw.get("file_port", 0)),
            auto_start=bool(raw.get("auto_start", True)),
        )

    def save_tunnel_config(self, cfg: TunnelConfig) -> None:
        """Persist tunnel config; secrets live in the 0600 config (or would be keyring)."""
        self.data["tunnel"] = {
            "enabled": cfg.enabled,
            "server_host": cfg.server_host,
            "server_port": cfg.server_port,
            "public_port": cfg.public_port,
            "file_port": cfg.file_port,
            "transport": cfg.transport,
            "auto_start": cfg.auto_start,
        }
        self.data["tunnel_secrets"] = {
            "token": cfg.token,
            "server_private_key": cfg.server_private_key,
            "server_public_key": cfg.server_public_key,
        }
        self.save()

    def clear_tunnel(self) -> None:
        """Remove tunnel config and secrets."""
        self.data.pop("tunnel", None)
        self.data.pop("tunnel_secrets", None)
        self.save()

    def filedrop_config(self) -> dict[str, Any]:
        """Return the file-drop configuration, with defaults when never configured."""
        raw = self.data.get("filedrop") or {}
        secrets = self.data.get("filedrop_secrets") or {}
        return {
            "enabled": bool(raw.get("enabled", False)),
            "port": int(raw.get("port", FILEDROP_DEFAULT_PORT)),
            "target_dir": str(raw.get("target_dir") or (Path.home() / "Downloads")),
            "policy": str(raw.get("policy", "auto")),
            "token": str(secrets.get("token", "")),
            "bind_host": str(
                raw.get("bind_host")
                or ("127.0.0.1" if self.data.get("listen_mode") == "localhost" else "0.0.0.0")
            ),
            "cert_path": str(self.tls_dir / "filedrop-cert.pem"),
            "key_path": str(self.tls_dir / "filedrop-key.pem"),
        }

    def save_filedrop(self, cfg: dict[str, Any]) -> None:
        """Persist file-drop config; the bearer token lives in the 0600 config."""
        self.data["filedrop"] = {
            "enabled": bool(cfg.get("enabled", False)),
            "port": int(cfg.get("port", FILEDROP_DEFAULT_PORT)),
            "target_dir": str(cfg.get("target_dir") or (Path.home() / "Downloads")),
            "policy": str(cfg.get("policy", "auto")),
        }
        self.data["filedrop_secrets"] = {"token": str(cfg.get("token", ""))}
        self.save()

    def clear_filedrop(self) -> None:
        """Remove file-drop config and secrets (certificate files are kept)."""
        self.data.pop("filedrop", None)
        self.data.pop("filedrop_secrets", None)
        self.save()

    def filedrop_cert_sans(self) -> list[str]:
        """SANs for the endpoint cert: localhost plus the tunnel host when set."""
        sans = ["localhost", "127.0.0.1"]
        host = str((self.data.get("tunnel") or {}).get("server_host", "") or "").strip()
        if host:
            sans.append(host)
        return sans

    def ensure_filedrop_cert(self) -> tuple[str, str]:
        """Ensure the endpoint certificate exists and matches the current SANs."""
        cfg = self.filedrop_config()
        filedrop_cert.ensure_endpoint_cert(
            cfg["cert_path"], cfg["key_path"], self.filedrop_cert_sans()
        )
        return cfg["cert_path"], cfg["key_path"]

    def mark_seen(self) -> None:
        if self.data.get("first_run"):
            self.data["first_run"] = False
            self.save()

    def reset(self) -> None:
        keyring.delete_password(self.dir)
        self._keyring_password = _UNSET
        self.data = dict(DEFAULTS)
        for target in (self.password_file, self.master_hash_file, self.log_file):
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
