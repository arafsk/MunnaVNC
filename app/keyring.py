"""Optional OS keyring storage via the Secret Service (`secret-tool`)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .paths import clean_subprocess_env, find_binary

SERVICE_ATTR = "freevnc-server"
LABEL = "FreeVNC Server master password"


def _account(directory: str | Path) -> str:
    return str(Path(directory).resolve())


def _tool() -> str | None:
    # Without a D-Bus session there is no Secret Service endpoint to talk to.
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return None
    tool = find_binary("secret-tool")
    if not tool:
        return None
    return tool


def keyring_available() -> bool:
    return _tool() is not None


def store_password(directory: str | Path, password: str) -> bool:
    tool = _tool()
    if not tool:
        return False
    try:
        proc = subprocess.run(
            [
                tool,
                "store",
                "--label",
                LABEL,
                "service",
                SERVICE_ATTR,
                "account",
                _account(directory),
            ],
            input=password.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
            env=clean_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def lookup_password(directory: str | Path) -> str | None:
    tool = _tool()
    if not tool:
        return None
    try:
        proc = subprocess.run(
            [tool, "lookup", "service", SERVICE_ATTR, "account", _account(directory)],
            capture_output=True,
            timeout=5,
            check=False,
            env=clean_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    secret = proc.stdout.decode("utf-8", "replace").rstrip("\r\n")
    return secret or None


def delete_password(directory: str | Path) -> bool:
    tool = _tool()
    if not tool:
        return False
    try:
        proc = subprocess.run(
            [tool, "clear", "service", SERVICE_ATTR, "account", _account(directory)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
            env=clean_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0
