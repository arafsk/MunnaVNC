"""Authentication helpers: master password, TigerVNC password file, PAM detection."""

from __future__ import annotations

import getpass
import os
import secrets
import subprocess
from pathlib import Path

from .paths import clean_subprocess_env, find_binary

PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"  # gitleaks:allow
MAX_VNC_PASSWORD_LEN = 8  # TigerVNC VncAuth uses up to 8 bytes
MAX_MASTER_PASSWORD_LEN = 128  # TLSPlain hash path supports long passwords
HASH_SALT_ALPHABET = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
PAM_SERVICE_CANDIDATES = ("tigervnc", "vnc", "login", "system-auth")


class AuthError(RuntimeError):
    pass


def validate_master_password(password: str) -> None:
    if not isinstance(password, str) or not password:
        raise AuthError("Password must not be empty.")
    if len(password) > MAX_MASTER_PASSWORD_LEN:
        raise AuthError(
            f"Master password supports at most {MAX_MASTER_PASSWORD_LEN} characters."
        )
    if "\n" in password or "\r" in password or "\x00" in password:
        raise AuthError("Password contains an invalid character.")
    if any(ord(ch) < 32 for ch in password):
        raise AuthError("Password contains a control character.")


def long_master_passwords_supported() -> bool:
    """Long passwords use TLSPlain and require the patched bundled TigerVNC engines."""
    return os.environ.get("FREEVNC_BUNDLED") == "1"


def generate_password(length: int = MAX_VNC_PASSWORD_LEN) -> str:
    if length < 4 or length > MAX_MASTER_PASSWORD_LEN:
        raise ValueError(f"Password length must be between 4 and {MAX_MASTER_PASSWORD_LEN}.")
    return "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(length))


def current_username() -> str:
    for key in ("SUDO_USER", "USER", "LOGNAME"):
        value = os.environ.get(key)
        if value:
            return value
    try:
        return getpass.getuser()
    except Exception:
        return "user"


def detect_pam_service() -> str | None:
    """Return an existing PAM service name usable for TLSPlain authentication."""
    for service in PAM_SERVICE_CANDIDATES:
        if Path(f"/etc/pam.d/{service}").is_file():
            return service
    return None


def write_vnc_password(password: str, output_path: Path) -> None:
    """Create a TigerVNC password file using the bundled/system vncpasswd -f."""
    validate_master_password(password)
    if len(password) > MAX_VNC_PASSWORD_LEN:
        raise AuthError(
            f"TigerVNC VNC password files support at most {MAX_VNC_PASSWORD_LEN} characters."
        )
    vncpasswd = find_binary("vncpasswd")
    if not vncpasswd:
        raise AuthError("vncpasswd was not found (bundle it or install tigervnc-scraping-server).")
    try:
        proc = subprocess.run(
            [vncpasswd, "-f"],
            input=(password + "\n").encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
            env=clean_subprocess_env(),
        )
    except OSError as exc:
        raise AuthError(f"Failed to run vncpasswd: {exc}") from exc
    if proc.returncode != 0 or len(proc.stdout) != 8:
        stderr = proc.stderr.decode("utf-8", "replace").strip()
        raise AuthError(f"vncpasswd failed: {stderr or 'unexpected output'}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(proc.stdout)
    try:
        os.chmod(output_path, 0o600)
    except OSError:
        pass


def vnc_password_file_valid(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size == 8
    except OSError:
        return False


def write_master_hash(password: str, output_path: Path) -> None:
    """Write a SHA-512 crypt hash ($6$) for the long-password TLSPlain master path."""
    validate_master_password(password)
    openssl = find_binary("openssl")
    if not openssl:
        raise AuthError("openssl was not found (bundle it or install openssl).")
    salt = "".join(secrets.choice(HASH_SALT_ALPHABET) for _ in range(16))
    try:
        proc = subprocess.run(
            [openssl, "passwd", "-6", "-salt", salt, "-stdin"],
            input=password.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            check=False,
            env=clean_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AuthError(f"Failed to run openssl passwd: {exc}") from exc
    hashed = proc.stdout.decode("utf-8", "replace").strip()
    if proc.returncode != 0 or not hashed.startswith("$6$") or "\n" in hashed:
        stderr = proc.stderr.decode("utf-8", "replace").strip()
        raise AuthError(f"openssl passwd failed: {stderr or 'unexpected output'}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fd = -1
            fh.write(hashed + "\n")
    finally:
        if fd != -1:
            os.close(fd)


def master_hash_file_valid(path: Path) -> bool:
    try:
        if not path.is_file():
            return False
        first = path.read_text(encoding="utf-8", errors="replace").splitlines()[0]
    except (OSError, IndexError):
        return False
    parts = first.split("$")
    return len(parts) == 4 and parts[1] == "6" and bool(parts[2]) and len(parts[3]) == 86
