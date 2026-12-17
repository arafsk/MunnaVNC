"""Security-relevant audit log (mode 0600, no secrets)."""

from __future__ import annotations

import os
import time
from pathlib import Path


def audit_file(directory: str | Path) -> Path:
    return Path(directory) / "audit.log"


def record(directory: str | Path, event: str, detail: str = "") -> None:
    """Append a timestamped audit line; best effort and never raises."""
    path = audit_file(directory)
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {event}"
    if detail:
        line += f" — {detail}"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        os.chmod(path, 0o600)
    except OSError:
        pass


def tail(directory: str | Path, limit: int = 200) -> str:
    path = audit_file(directory)
    if not path.is_file():
        return ""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-max(1, int(limit)):])


def clear(directory: str | Path) -> None:
    path = audit_file(directory)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        os.chmod(path, 0o600)
    except OSError:
        pass
