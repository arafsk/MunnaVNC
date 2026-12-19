"""TLS certificate for the file-drop endpoint.

The endpoint is HTTPS and uses its own certificate (with SANs for localhost,
the tunnel host, etc.) so the VNC certificate and its fingerprint flow stay
untouched.
"""

from __future__ import annotations

import ipaddress
import os
import shutil
import subprocess
from pathlib import Path

from ..paths import clean_subprocess_env, find_binary

_DAYS = "3650"
_CN = "FreeVNC File Drop"


def _with_defaults(sans: list[str]) -> list[str]:
    """Endpoint certs always cover localhost/loopback plus any extra names."""
    result = ["localhost", "127.0.0.1"]
    for raw in sans:
        name = str(raw).strip()
        if name and name not in result:
            result.append(name)
    return result


def _san_entries(names: list[str]) -> str:
    entries: list[str] = []
    seen: set[str] = set()
    for raw in names:
        name = str(raw).strip()
        if not name:
            continue
        try:
            ip = ipaddress.ip_address(name)
        except ValueError:
            entry = f"DNS:{name}"
        else:
            entry = f"IP:{ip}"
        if entry not in seen:
            seen.add(entry)
            entries.append(entry)
    if not entries:
        entries = ["DNS:localhost", "IP:127.0.0.1"]
    return ",".join(entries)


def _cert_sans(cert_path: Path) -> set[str]:
    if not cert_path.is_file():
        return set()
    proc = subprocess.run(
        ["openssl", "x509", "-in", str(cert_path), "-noout", "-ext", "subjectAltName"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return set()
    text = proc.stdout
    if ":" not in text:
        return set()
    body = text.split(":", 1)[1]
    entries: set[str] = set()
    for part in body.split(","):
        part = part.strip()
        if not part:
            continue
        if part.startswith("IP Address:"):
            part = "IP:" + part.split(":", 1)[1]
        entries.add(part)
    return entries


def make_endpoint_cert(
    cert_path: str | Path,
    key_path: str | Path,
    sans: list[str],
) -> tuple[Path, Path]:
    """Generate a self-signed endpoint certificate with the given SANs."""
    cert_path = Path(cert_path)
    key_path = Path(key_path)
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    openssl = find_binary("openssl")
    if not openssl:
        raise RuntimeError("openssl not found. Install openssl or bundle it in the AppImage.")
    cmd = [
        openssl,
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-sha256",
        "-nodes",
        "-keyout",
        str(key_path),
        "-out",
        str(cert_path),
        "-days",
        _DAYS,
        "-subj",
        f"/CN={_CN}",
        "-addext",
        f"subjectAltName={_san_entries(_with_defaults(list(sans)))}",
    ]
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=clean_subprocess_env(),
    )
    if proc.returncode != 0 or not cert_path.is_file() or not key_path.is_file():
        detail = proc.stderr.decode("utf-8", "replace").strip()[-500:]
        raise RuntimeError(f"openssl failed to generate file-drop certificate: {detail}")
    try:
        os.chmod(key_path, 0o600)
        os.chmod(cert_path, 0o644)
    except OSError:
        pass
    return cert_path, key_path


def ensure_endpoint_cert(
    cert_path: str | Path,
    key_path: str | Path,
    sans: list[str],
) -> tuple[Path, Path]:
    """Generate the endpoint certificate when missing or when its SANs change."""
    cert_path = Path(cert_path)
    key_path = Path(key_path)
    desired = set(_san_entries(_with_defaults(list(sans))).split(","))
    if cert_path.is_file() and key_path.is_file() and _cert_sans(cert_path) == desired:
        return cert_path, key_path
    return make_endpoint_cert(cert_path, key_path, sans)