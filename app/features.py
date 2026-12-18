"""Feature registry used by the UI and documentation."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Feature:
    id: str
    title: str
    description: str
    status: str  # "active" | "coming_soon"
    category: str
    icon: str = "•"


FEATURES: tuple[Feature, ...] = (
    Feature(
        "direct_lan",
        "Direct LAN server",
        "Standard RFB/TLS server reachable by IP address on your local network.",
        "active",
        "network",
        "⇄",
    ),
    Feature(
        "master_password",
        "Master password + TLS",
        "TigerVNC TLSVnc (up to 8 chars) or TLSPlain with username master (9–128 chars) plus optional OS keyring storage and certificate fingerprint verification.",
        "active",
        "security",
        "◆",
    ),
    Feature(
        "system_password",
        "Linux $USER password (PAM)",
        "Optional TigerVNC TLSPlain login using the server account's Linux password via PAM.",
        "active",
        "security",
        "◉",
    ),
    Feature(
        "listen_scope",
        "LAN / localhost access control",
        "Restrict the server to 127.0.0.1 or allow LAN connections, with firewall allow-port guidance.",
        "active",
        "security",
        "⇄",
    ),
    Feature(
        "audit_log",
        "Audit log & brute-force limits",
        "0600 audit trail of server/auth/settings events plus TigerVNC blacklist on repeated failed logins.",
        "active",
        "security",
        "≡",
    ),
    Feature(
        "auto_tunnel",
        "Remote access tunnel (self-hosted relay)",
        "Outbound tunnel to the user's own VPS (rathole): the app shows the public endpoint and tunnel status, and prebuilt VNC clients can connect remotely without client setup.",
        "active",
        "network",
        "☁",
    ),
    Feature(
        "mesh_network",
        "Mesh network (Tailscale-style)",
        "Peer-to-peer WireGuard mesh with coordination server. Requires a companion client app.",
        "coming_soon",
        "network",
        "◇",
    ),
    Feature(
        "code_connect",
        "Code Connect",
        "One-time guest access codes with approval flow.",
        "coming_soon",
        "remote",
        "#",
    ),
    Feature(
        "file_transfer",
        "File transfer",
        "Bidirectional file browsing and transfer protocol extension.",
        "coming_soon",
        "session",
        "▣",
    ),
    Feature(
        "multi_monitor",
        "Multi-monitor selection",
        "Choose which X11 monitor or geometry region to share.",
        "coming_soon",
        "display",
        "▤",
    ),
    Feature(
        "audio",
        "Remote audio",
        "Stream remote desktop audio to supported clients.",
        "coming_soon",
        "session",
        "♪",
    ),
    Feature(
        "chat",
        "Chat",
        "In-session text chat with connected clients.",
        "coming_soon",
        "session",
        "▭",
    ),
    Feature(
        "annotation",
        "Annotation",
        "Draw markup over the remote desktop during support sessions.",
        "coming_soon",
        "session",
        "✎",
    ),
    Feature(
        "screen_recording",
        "Screen recording",
        "Record sessions to disk with configurable quality.",
        "coming_soon",
        "session",
        "●",
    ),
    Feature(
        "printing",
        "Remote printing",
        "Redirect remote print jobs to the client's default printer.",
        "coming_soon",
        "session",
        "▦",
    ),
    Feature(
        "clipboard_sync",
        "Clipboard sync",
        "X11: automatic text clipboard sync with any RFB client (TigerVNC Viewer, Remmina, RealVNC). "
        "Wayland: not available with the bundled TigerVNC 1.16.2 w0vncserver.",
        "active",
        "session",
        "☰",
    ),
    Feature(
        "wayland",
        "Wayland backend",
        "TigerVNC w0vncserver capture and input for GNOME/KDE portals and wlroots compositors.",
        "active",
        "display",
        "◐",
    ),
    Feature(
        "permissions",
        "Users & permissions",
        "View-only, input-only, custom permission groups and audit log.",
        "coming_soon",
        "security",
        "◈",
    ),
    Feature(
        "on_demand",
        "On-Demand Assist",
        "Attended support sessions with session codes and customer approval.",
        "coming_soon",
        "remote",
        "✦",
    ),
    Feature(
        "mobile_client",
        "Mobile/Windows/Mac client",
        "Companion cross-platform client app with embedded tunnel support.",
        "coming_soon",
        "clients",
        "▯",
    ),
)


def get_feature(feature_id: str) -> Feature | None:
    for feature in FEATURES:
        if feature.id == feature_id:
            return feature
    return None


def features_by_category(category: str) -> list[Feature]:
    return [feature for feature in FEATURES if feature.category == category]


def coming_soon_ids() -> list[str]:
    return [feature.id for feature in FEATURES if feature.status == "coming_soon"]
