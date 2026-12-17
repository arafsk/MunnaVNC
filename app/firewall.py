"""Best-effort host firewall detection and copyable allow-port commands."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass

from .paths import clean_subprocess_env


@dataclass(frozen=True)
class FirewallInfo:
    tool: str  # "ufw" | "firewalld" | "other" | "none" | "localhost"
    state: str  # "active" | "inactive" | "unknown" | "not-installed" | "n/a"
    summary: str
    command: str | None = None


def _run_command(cmd: list[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            env=clean_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def detect_firewall(port: int, listen_mode: str = "lan") -> FirewallInfo:
    """Detect common firewalls without requiring root; return guidance + optional command."""
    port = int(port)
    if listen_mode == "localhost":
        return FirewallInfo(
            tool="localhost",
            state="n/a",
            summary=(
                "Localhost-only mode is enabled: LAN clients are not accepted, so no firewall "
                "allow rule is needed for remote access."
            ),
            command=None,
        )

    ufw = shutil.which("ufw")
    if ufw:
        proc = _run_command([ufw, "status"])
        output = ""
        returncode = 1
        if proc is not None:
            output = (proc.stdout + "\n" + proc.stderr).strip()
            returncode = proc.returncode
        lowered = output.lower()
        command = f"sudo ufw allow {port}/tcp"
        if "status: active" in lowered:
            return FirewallInfo(
                tool="ufw",
                state="active",
                summary=(
                    f"ufw is active. If LAN clients cannot connect, allow TCP port {port} "
                    "with the command below."
                ),
                command=command,
            )
        if "status: inactive" in lowered:
            return FirewallInfo(
                tool="ufw",
                state="inactive",
                summary="ufw is installed but inactive; no ufw rule is needed.",
                command=None,
            )
        if returncode != 0 or "root" in lowered or "permission" in lowered:
            return FirewallInfo(
                tool="ufw",
                state="unknown",
                summary=(
                    f"ufw is installed, but its status requires root. If LAN clients cannot "
                    f"connect, allow TCP port {port} with the command below."
                ),
                command=command,
            )
        return FirewallInfo(
            tool="ufw",
            state="unknown",
            summary=(
                f"ufw is installed (status unknown). If LAN clients cannot connect, allow TCP "
                f"port {port} with the command below."
            ),
            command=command,
        )

    firewall_cmd = shutil.which("firewall-cmd")
    if firewall_cmd:
        proc = _run_command([firewall_cmd, "--state"])
        output = ""
        returncode = 1
        if proc is not None:
            output = (proc.stdout + "\n" + proc.stderr).strip()
            returncode = proc.returncode
        lowered = output.lower()
        command = (
            f"sudo firewall-cmd --permanent --add-port={port}/tcp && "
            "sudo firewall-cmd --reload"
        )
        if returncode == 0 and "running" in lowered and "not running" not in lowered:
            return FirewallInfo(
                tool="firewalld",
                state="active",
                summary=(
                    f"firewalld is running. If LAN clients cannot connect, allow TCP port {port} "
                    "with the command below."
                ),
                command=command,
            )
        if "not running" in lowered:
            return FirewallInfo(
                tool="firewalld",
                state="inactive",
                summary="firewalld is installed but not running; no firewalld rule is needed.",
                command=None,
            )
        return FirewallInfo(
            tool="firewalld",
            state="unknown",
            summary=(
                f"firewalld tooling is installed (status unknown). If LAN clients cannot connect, "
                f"allow TCP port {port} with the command below."
            ),
            command=command,
        )

    if shutil.which("nft") or shutil.which("iptables"):
        return FirewallInfo(
            tool="other",
            state="unknown",
            summary=(
                f"No active ufw/firewalld detected. If you use nftables/iptables, allow TCP "
                f"port {port} in your ruleset."
            ),
            command=None,
        )

    return FirewallInfo(
        tool="none",
        state="not-installed",
        summary=(
            f"No common host firewall (ufw/firewalld) detected. If LAN clients cannot connect, "
            f"check your network firewall for TCP port {port}."
        ),
        command=None,
    )
