"""Filesystem and bundled-binary path helpers."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import APP_ID


def config_dir() -> Path:
    """Return the per-user config directory, creating it with 0700 permissions."""
    override = os.environ.get("FREEVNC_CONFIG_DIR")
    if override:
        path = Path(override).expanduser()
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        path = Path(base).expanduser() / APP_ID
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _bundle_candidates() -> list[Path]:
    candidates: list[Path] = []
    env_dir = os.environ.get("FREEVNC_BIN_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        candidates.extend([base / "bin", base / "resources" / "bin", base])
    # Repository-local dev binaries (optional)
    repo = Path(__file__).resolve().parent.parent
    candidates.extend([repo / "packaging" / "bin", repo / "resources" / "bin"])
    return candidates


def find_binary(name: str) -> str | None:
    """Locate a tool: bundled bin dir first, then PATH."""
    for directory in _bundle_candidates():
        candidate = directory / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which(name)


def resource_path(*parts: str) -> Path:
    """Return a path to a bundled resource (works in dev and PyInstaller)."""
    meipass = getattr(sys, "_MEIPASS", None)
    roots = []
    if meipass:
        roots.append(Path(meipass))
    roots.append(Path(__file__).resolve().parent.parent)
    for root in roots:
        candidate = root.joinpath(*parts)
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent.parent.joinpath(*parts)


def autostart_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base).expanduser() / "autostart" / f"{APP_ID}.desktop"


def clean_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment safe for spawning host/bundled child processes.

    PyInstaller sets LD_LIBRARY_PATH to its private _internal directory for the
    main process. Child processes must NOT inherit those library paths, or host
    binaries (dirname, ip, xrandr, ...) can load bundled system libraries with
    incompatible symbol versions (e.g. libsystemd).
    """
    env = os.environ.copy()
    ld_value = env.get("LD_LIBRARY_PATH", "")
    meipass = getattr(sys, "_MEIPASS", None)
    kept: list[str] = []
    for entry in ld_value.split(":"):
        if not entry:
            continue
        if "_internal" in entry:
            continue
        if meipass and (entry == meipass or entry.startswith(meipass.rstrip("/") + "/")):
            continue
        kept.append(entry)
    if kept:
        env["LD_LIBRARY_PATH"] = ":".join(kept)
    else:
        env.pop("LD_LIBRARY_PATH", None)
    if extra:
        env.update(extra)
    return env
