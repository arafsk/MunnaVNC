"""Main application window for FreeVNC Server."""

from __future__ import annotations

import os
import secrets
import subprocess
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .. import APP_NAME, __version__, audit  # noqa: E402
from .. import tunnel as tunnel_mod  # noqa: E402
from ..auth import (  # noqa: E402
    AuthError,
    MAX_MASTER_PASSWORD_LEN,
    current_username,
    detect_pam_service,
    validate_master_password,
)
from ..config import ConfigStore, autostart_enabled, set_autostart  # noqa: E402
from ..engine import (  # noqa: E402
    EngineError,
    ServerEngine,
    certificate_fingerprint,
    detect_session,
)
from ..filedrop.endpoint import FileDropController  # noqa: E402
from ..firewall import detect_firewall  # noqa: E402
from ..features import FEATURES, features_by_category, get_feature  # noqa: E402
from ..network import connection_string, list_local_ipv4, list_monitors  # noqa: E402
from ..paths import clean_subprocess_env, resource_path  # noqa: E402
from .widgets import (  # noqa: E402
    copy_to_clipboard,
    make_badge,
    make_button,
    make_card,
    make_label,
    make_row,
    make_stat,
    set_badge,
    show_coming_soon,
    show_error_dialog,
    show_message_dialog,
)

PAGE_DEFS = [
    ("dashboard", "Dashboard", "◉"),
    ("connection", "Connection", "⇄"),
    ("authentication", "Authentication", "◆"),
    ("network", "Network", "☁"),
    ("display", "Display", "▤"),
    ("sessions", "Session Features", "✦"),
    ("logs", "Logs", "≡"),
    ("settings", "Settings", "⚙"),
    ("about", "About", "ⓘ"),
]


def clipboard_state(session) -> dict[str, object]:
    """Describe clipboard support for a detected display session.

    Returns badge, status, engine, how-to text, and whether a test button exists.
    Only a supported X11 session is active; Wayland (supported or not) and the
    absence of an X11 session are explicitly distinguished.
    """
    if session.session_type == "x11" and session.supported:
        return {
            "badge": "Active (X11)",
            "status": (
                "Active — the local X clipboard is shared with connected VNC clients. "
                "Copy text here and paste it in your VNC client, or copy text in the "
                "VNC session and paste it here."
            ),
            "engine": "Engine: x0vncserver (TigerVNC X11 server).",
            "howto": (
                "How to test: click Copy test text, then paste it into your VNC client. "
                "To test the other direction, copy text inside the VNC session and paste it here."
            ),
            "test_button": True,
        }
    if session.session_type == "wayland":
        if session.supported:
            return {
                "badge": "Unavailable (Wayland)",
                "status": (
                    "Not available — the bundled w0vncserver 1.16.2 has no clipboard "
                    "support. Clipboard stays unavailable until the engine is replaced "
                    "with a build that supports w0vncserver clipboard."
                ),
                "engine": "Engine: w0vncserver (TigerVNC Wayland server).",
                "howto": (
                    "No test action is available on Wayland with this engine build. "
                    "Clipboard support requires a newer w0vncserver."
                ),
                "test_button": False,
            }
        return {
            "badge": "Unavailable (Wayland)",
            "status": f"Not available — {session.message}",
            "engine": "Engine: w0vncserver (not available).",
            "howto": (
                "Wayland is detected, but w0vncserver is not available. Use a TigerVNC "
                "build that provides w0vncserver before expecting clipboard support."
            ),
            "test_button": False,
        }
    return {
        "badge": "Unavailable (no X11)",
        "status": f"Not available — {session.message or 'No X11 session is available.'}",
        "engine": "Engine: — (no X11 session).",
        "howto": "Start the app in an X11 session to use clipboard sync.",
        "test_button": False,
    }


class MainWindow(Gtk.Window):
    def __init__(
        self,
        config: ConfigStore,
        engine: ServerEngine,
        start_page: str = "dashboard",
        auto_refresh: bool = True,
    ):
        super().__init__(title=f"{APP_NAME} — Remote Access Server")
        self.config = config
        self.engine = engine
        self.tunnel_proc = tunnel_mod.TunnelProcess(config.dir)
        self._tunnel_cfg = config.tunnel_config()
        self.filedrop_proc = FileDropController(ask_decider=self._ask_filedrop)
        self.set_default_size(1180, 800)
        self.set_size_request(980, 680)
        self.set_border_width(0)
        self._pages: dict[str, Gtk.Box] = {}
        self._nav_buttons: dict[str, Gtk.Button] = {}
        self._initial_page = start_page if start_page in {k for k, _, _ in PAGE_DEFS} else "dashboard"
        self._current_page = "dashboard"
        self._dynamic: dict[str, Gtk.Widget] = {}
        self.start_buttons: list[Gtk.Button] = []
        self.coming_soon_buttons: dict[str, Gtk.Button] = {}
        self._updating = False
        self._password_visible = False
        self._auth_password_visible = False
        self._addr_sig: tuple | None = None
        self._toast_timer: int | None = None
        self._firewall_command: str | None = None
        self.listen_switch: Gtk.Switch | None = None

        self._load_css()
        self._build_ui()
        self.show_page(start_page)
        self.refresh()

        self.engine._on_log = lambda line: GLib.idle_add(self._on_engine_log, line)
        self.connect("destroy", self._on_destroy)
        if auto_refresh:
            GLib.timeout_add(1000, self._tick)
        if self.config.get("start_on_launch") or os.environ.get("FREEVNC_AUTOSTART") == "1":
            GLib.timeout_add(450, self._startup_start)

    # ---------- setup ----------
    def show_all(self) -> None:
        """Show widgets, then restore the requested start page (GTK resets stack on show_all)."""
        super().show_all()
        self.show_page(self._initial_page)

    def _load_css(self) -> None:
        css_path = resource_path("app", "ui", "style.css")
        if css_path.is_file():
            provider = Gtk.CssProvider()
            provider.load_from_path(str(css_path))
            screen = Gdk.Screen.get_default()
            if screen is not None:
                Gtk.StyleContext.add_provider_for_screen(
                    screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )

    def _new_page(self) -> Gtk.Box:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        page.get_style_context().add_class("page")
        page.set_hexpand(True)
        return page

    def _wrap_scroll(self, page: Gtk.Box) -> Gtk.ScrolledWindow:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.get_style_context().add_class("content-area")
        scroll.add(page)
        return scroll

    def _build_ui(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.add(root)

        root.pack_start(self._build_sidebar(), False, False, 0)

        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        main.set_hexpand(True)
        root.pack_start(main, True, True, 0)
        main.pack_start(self._build_topbar(), False, False, 0)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(140)
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        main.pack_start(self.stack, True, True, 0)

        builders = {
            "dashboard": self._build_dashboard_page,
            "connection": self._build_connection_page,
            "authentication": self._build_authentication_page,
            "network": self._build_network_page,
            "display": self._build_display_page,
            "sessions": self._build_sessions_page,
            "logs": self._build_logs_page,
            "settings": self._build_settings_page,
            "about": self._build_about_page,
        }
        for key, _title, _icon in PAGE_DEFS:
            page = builders[key]()
            self._pages[key] = page
            self.stack.add_named(self._wrap_scroll(page), key)

    def _build_sidebar(self) -> Gtk.Box:
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sidebar.set_size_request(236, -1)
        sidebar.get_style_context().add_class("sidebar")

        brand = make_row(10)
        brand.set_margin_bottom(14)
        mark = Gtk.Label(label="FV")
        mark.set_size_request(40, 40)
        mark.set_halign(Gtk.Align.CENTER)
        mark.set_valign(Gtk.Align.CENTER)
        mark.get_style_context().add_class("brand-mark")
        brand.pack_start(mark, False, False, 0)
        brand_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        brand_text.pack_start(make_label(APP_NAME, "brand-title"), False, False, 0)
        brand_text.pack_start(make_label("Linux X11 + Wayland • TigerVNC", "brand-subtitle"), False, False, 0)
        brand.pack_start(brand_text, False, False, 0)
        sidebar.pack_start(brand, False, False, 0)

        section_label = make_label("NAVIGATION", "sidebar-section")
        section_label.set_margin_start(6)
        section_label.set_margin_bottom(4)
        sidebar.pack_start(section_label, False, False, 0)

        for key, title, icon in PAGE_DEFS:
            button = Gtk.Button()
            button.set_relief(Gtk.ReliefStyle.NONE)
            button.get_style_context().add_class("nav-button")
            row = make_row(10)
            row.pack_start(make_label(icon, "nav-icon"), False, False, 0)
            row.pack_start(make_label(title), False, False, 0)
            button.add(row)
            button.connect("clicked", lambda _b, k=key: self.show_page(k))
            sidebar.pack_start(button, False, False, 0)
            self._nav_buttons[key] = button

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        sidebar.pack_start(spacer, True, True, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        footer.set_margin_start(6)
        footer.pack_start(make_label(f"v{__version__} Prototype", "sidebar-footer"), False, False, 0)
        footer.pack_start(make_label("Engine: TigerVNC", "sidebar-footer"), False, False, 0)
        sidebar.pack_start(footer, False, False, 0)
        return sidebar

    def _build_topbar(self) -> Gtk.Box:
        topbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        topbar.get_style_context().add_class("topbar")
        self.page_title_label = make_label("Dashboard", "page-title")
        topbar.pack_start(self.page_title_label, False, False, 0)
        self.toast_label = make_label("", "toast")
        topbar.pack_start(self.toast_label, True, True, 0)
        self.status_pill = Gtk.Label(label="● Stopped")
        self.status_pill.get_style_context().add_class("status-pill")
        self.status_pill.get_style_context().add_class("status-stopped")
        topbar.pack_end(self._make_start_button(), False, False, 0)
        topbar.pack_end(self.status_pill, False, False, 0)
        return topbar

    def _make_start_button(self) -> Gtk.Button:
        button = make_button("Start Server", "success", self.toggle_server)
        self.start_buttons.append(button)
        return button

    # ---------- pages ----------
    def _build_dashboard_page(self) -> Gtk.Box:
        page = self._new_page()

        banner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        banner.get_style_context().add_class("banner-warning")
        banner_label = make_label("", wrap=True)
        banner.pack_start(banner_label, False, False, 0)
        self._dynamic["banner_box"] = banner
        self._dynamic["banner_label"] = banner_label
        page.pack_start(banner, False, False, 0)

        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        hero.get_style_context().add_class("card-hero")
        head = make_row(12)
        head_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        head_box.set_hexpand(True)
        head_box.pack_start(make_label("Remote access server", "hero-title"), False, False, 0)
        head_box.pack_start(
            make_label(
                "Fast TigerVNC-powered X11 & Wayland server • no account • direct LAN access",
                "body",
            ),
            False,
            False,
            0,
        )
        head.pack_start(head_box, True, True, 0)
        self._dynamic["hero_badge"] = make_badge("Stopped", "muted")
        head.pack_end(self._dynamic["hero_badge"], False, False, 0)
        hero.pack_start(head, False, False, 0)

        info_row = make_row(18)
        addr_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        addr_col.set_hexpand(True)
        addr_col.pack_start(make_label("CONNECTION ADDRESS", "section-title"), False, False, 0)
        self._dynamic["dash_address"] = make_label("127.0.0.1:5900", "hero-value", selectable=True)
        addr_col.pack_start(self._dynamic["dash_address"], False, False, 0)
        addr_col.pack_start(
            make_label("Give this address to your VNC client on the same network.", "muted"),
            False,
            False,
            0,
        )
        info_row.pack_start(addr_col, True, True, 0)

        pw_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        pw_col.set_hexpand(True)
        pw_col.pack_start(make_label("MASTER PASSWORD", "section-title"), False, False, 0)
        self._dynamic["dash_password"] = make_label("••••••••", "hero-value", selectable=True)
        pw_col.pack_start(self._dynamic["dash_password"], False, False, 0)
        self._dynamic["dash_password_note"] = make_label(
            "TigerVNC TLSVnc password (up to 8 chars)", "muted", wrap=True
        )
        pw_col.pack_start(self._dynamic["dash_password_note"], False, False, 0)
        info_row.pack_start(pw_col, True, True, 0)
        hero.pack_start(info_row, False, False, 0)

        actions = make_row(8)
        self.dashboard_start_btn = self._make_start_button()
        actions.pack_start(self.dashboard_start_btn, False, False, 0)
        actions.pack_start(
            make_button("Copy Address", "secondary", self.copy_primary_address), False, False, 0
        )
        actions.pack_start(
            make_button("Reveal Password", "ghost", self.toggle_password_visibility), False, False, 0
        )
        actions.pack_start(
            make_button("Copy Password", "ghost", self.copy_master_password), False, False, 0
        )
        actions.pack_start(
            make_button("Change Password", "secondary", self.change_master_password_dialog),
            False,
            False,
            0,
        )
        actions.pack_start(
            make_button(
                "Open Remote access",
                "secondary",
                lambda: self.show_page("connection"),
            ),
            False,
            False,
            0
        )
        self._dynamic["dash_open_remote_btn"] = actions.get_children()[-1]
        hero.pack_start(actions, False, False, 0)
        page.pack_start(hero, False, False, 0)

        stats = make_row(12)
        for key, caption in (
            ("dash_stat_status", "SERVER STATUS"),
            ("dash_stat_clients", "CLIENTS CONNECTED"),
            ("dash_stat_display", "DISPLAY"),
            ("dash_stat_port", "PORT"),
        ):
            stat_card = make_card(children=[], expand=True)
            value = make_label("—")
            stat_card.pack_start(make_stat(caption, value), True, True, 0)
            self._dynamic[key] = value
            stats.pack_start(stat_card, True, True, 0)
        page.pack_start(stats, False, False, 0)

        cards_row = make_row(12)
        auth_card = make_card(
            "Authentication mode",
            "Master password by default, or toggle Linux user PAM password.",
            expand=True,
        )
        self._dynamic["dash_auth_label"] = make_label("Master password (TLSVnc)", "body", wrap=True)
        auth_card.pack_start(self._dynamic["dash_auth_label"], False, False, 0)
        auth_card.pack_start(
            make_button("Open Authentication", "secondary", lambda: self.show_page("authentication")),
            False,
            False,
            0,
        )
        cards_row.pack_start(auth_card, True, True, 0)

        net_card = make_card(
            "Network",
            "Direct LAN is active. Remote access via your own VPS relay is available (see Connection).",
            expand=True,
        )
        self._dynamic["dash_net_label"] = make_label("Direct / LAN", "body", wrap=True)
        net_card.pack_start(self._dynamic["dash_net_label"], False, False, 0)
        net_card.pack_start(
            make_button("Open Network", "secondary", lambda: self.show_page("network")),
            False,
            False,
            0,
        )
        cards_row.pack_start(net_card, True, True, 0)
        page.pack_start(cards_row, False, False, 0)

        cap_card = make_card(
            "Capabilities & roadmap",
            "Working features are marked Active. Future features open a Coming Soon dialog.",
        )
        for feature in FEATURES:
            row = make_row(10)
            row.pack_start(make_label(feature.icon, "feature-icon"), False, False, 0)
            text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            text_box.set_hexpand(True)
            text_box.pack_start(make_label(feature.title, "body"), False, False, 0)
            text_box.pack_start(make_label(feature.description, "muted", wrap=True), False, False, 0)
            row.pack_start(text_box, True, True, 0)
            if feature.id == "clipboard_sync":
                session = detect_session()
                state = clipboard_state(session)
                badge_text = str(state["badge"])
                badge = make_badge(
                    badge_text,
                    "success" if badge_text == "Active (X11)" else "warning",
                )
                self._dynamic["dash_clipboard_badge"] = badge
                row.pack_end(badge, False, False, 0)
                cap_card.pack_start(row, False, False, 0)
                cap_card.pack_start(
                    Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0
                )
                continue
            if feature.status == "active":
                row.pack_end(make_badge("Active", "success"), False, False, 0)
            else:
                row.pack_end(
                    make_button(
                        "Coming Soon",
                        "coming",
                        lambda _b=None, fid=feature.id: self.open_coming_soon(fid),
                    ),
                    False,
                    False,
                    0,
                )
            cap_card.pack_start(row, False, False, 0)
            cap_card.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 0)
        page.pack_start(cap_card, False, False, 0)
        return page

    def _build_connection_page(self) -> Gtk.Box:
        page = self._new_page()

        primary_card = make_card(
            "Direct LAN connection",
            "Use this address and port in TigerVNC Viewer on the same network.",
            css="card-hero",
        )
        row = make_row(12)
        self._dynamic["conn_primary_label"] = make_label("", "hero-value", selectable=True)
        row.pack_start(self._dynamic["conn_primary_label"], True, True, 0)
        row.pack_start(
            make_button("Copy Address", "primary", self.copy_primary_address), False, False, 0
        )
        primary_card.pack_start(row, False, False, 0)
        self._dynamic["conn_summary_label"] = make_label("", "muted")
        primary_card.pack_start(self._dynamic["conn_summary_label"], False, False, 0)
        page.pack_start(primary_card, False, False, 0)

        addresses_card = make_card("Network addresses", "Select or copy an IPv4 address reachable by your client.")
        self._dynamic["addr_list_box"] = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        addresses_card.pack_start(self._dynamic["addr_list_box"], False, False, 0)
        page.pack_start(addresses_card, False, False, 0)

        port_card = make_card("Server port")
        port_row = make_row(10)
        self.port_spin = Gtk.SpinButton.new_with_range(1024, 65535, 1)
        self.port_spin.set_value(int(self.config.get("port", 5900)))
        self.port_spin.set_width_chars(7)
        port_row.pack_start(self.port_spin, False, False, 0)
        port_row.pack_start(
            make_button("Apply & Restart", "primary", self.apply_port), False, False, 0
        )
        port_row.pack_start(
            make_label("5900 is the standard VNC port; a free port is picked automatically.", "muted"),
            True,
            True,
            0,
        )
        port_card.pack_start(port_row, False, False, 0)
        page.pack_start(port_card, False, False, 0)

        security_card = make_card(
            "Connection security",
            "How clients authenticate and which certificate to verify.",
        )
        self._dynamic["conn_auth_detail_label"] = make_label("", "body", wrap=True)
        security_card.pack_start(self._dynamic["conn_auth_detail_label"], False, False, 0)
        self._dynamic["keyring_status_label"] = make_label("", "muted", wrap=True)
        security_card.pack_start(self._dynamic["keyring_status_label"], False, False, 0)
        fp_row = make_row(10)
        self._dynamic["cert_fingerprint_label"] = make_label(
            "Certificate SHA-256 fingerprint: —", "mono", selectable=True, wrap=True
        )
        fp_row.pack_start(self._dynamic["cert_fingerprint_label"], True, True, 0)
        fp_row.pack_start(
            make_button("Copy Fingerprint", "ghost", self.copy_cert_fingerprint),
            False,
            False,
            0,
        )
        security_card.pack_start(fp_row, False, False, 0)
        page.pack_start(security_card, False, False, 0)

        guide_card = make_card("Connect with TigerVNC Viewer")
        steps = [
            "1. Open TigerVNC Viewer on the client machine.",
            "2. Enter the connection address shown above (for example 192.168.1.20:5900).",
            "3. 8-character master password: choose VeNCrypt TLSVnc and enter the master password.",
            "4. Long master password (9–128 chars): choose VeNCrypt TLSPlain, username master (bundled AppImage).",
            "   When Linux password auth is enabled, choose TLSPlain and enter your Linux username + password.",
            "5. Verify the certificate SHA-256 fingerprint shown above on first connect, then accept the local self-signed certificate prompt.",
            "6. On Wayland (GNOME/KDE), approve the desktop screen-sharing prompt when the first viewer connects.",
        ]
        for step in steps:
            guide_card.pack_start(make_label(step, "body", wrap=True), False, False, 0)
        page.pack_start(guide_card, False, False, 0)

        firewall = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        firewall.get_style_context().add_class("banner-info")
        firewall.pack_start(
            make_label(
                "Firewall note: if the client cannot connect, make sure TCP port 5900 (or the chosen "
                "port) is allowed in ufw/firewalld for your LAN. No port forwarding is needed on the same LAN.",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(firewall, False, False, 0)

        page.pack_start(self._build_tunnel_card(), False, False, 0)
        page.pack_start(self._build_filedrop_card(), False, False, 0)
        return page

    def _build_tunnel_card(self) -> Gtk.Box:
        """Remote-access (relay tunnel) card on the Connection page."""
        card = make_card(
            "Remote access (relay tunnel)",
            "The app connects outbound to rathole on your VPS, which exposes a public port. "
            "Any standard VNC client can connect to that public address — no client setup.",
        )
        row = make_row(12)
        self.tunnel_toggle = Gtk.Switch()
        self.tunnel_toggle.set_valign(Gtk.Align.CENTER)
        self.tunnel_toggle.connect("notify::active", self._on_tunnel_toggled)
        row.pack_start(self.tunnel_toggle, False, False, 0)
        self._dynamic["tun_toggle"] = self.tunnel_toggle
        self._dynamic["tun_status_badge"] = make_badge("Disabled", "muted")
        row.pack_start(self._dynamic["tun_status_badge"], False, False, 0)
        self._dynamic["tun_endpoint_label"] = make_label("—", "mono", selectable=True)
        row.pack_start(self._dynamic["tun_endpoint_label"], True, True, 0)
        card.pack_start(row, False, False, 0)

        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        grid_row = make_row(10)
        grid_row.pack_start(make_label("VPS host:", "body"), False, False, 0)
        self.tun_host_entry = Gtk.Entry()
        self.tun_host_entry.set_placeholder_text("relay.example.com or VPS IP")
        self.tun_host_entry.set_width_chars(30)
        grid_row.pack_start(self.tun_host_entry, True, True, 0)
        self._dynamic["tun_host_entry"] = self.tun_host_entry
        form.pack_start(grid_row, False, False, 0)

        grid_row = make_row(10)
        grid_row.pack_start(make_label("Control port:", "body"), False, False, 0)
        self.tun_ctrl_spin = Gtk.SpinButton.new_with_range(1024, 65535, 1)
        self.tun_ctrl_spin.set_width_chars(7)
        grid_row.pack_start(self.tun_ctrl_spin, False, False, 0)
        grid_row.pack_start(make_label("Public port:", "body"), False, False, 0)
        self.tun_pub_spin = Gtk.SpinButton.new_with_range(1024, 65535, 1)
        self.tun_pub_spin.set_width_chars(7)
        grid_row.pack_start(self.tun_pub_spin, False, False, 0)
        form.pack_start(grid_row, False, False, 0)

        grid_row = make_row(10)
        grid_row.pack_start(make_label("File drop public port:", "body"), False, False, 0)
        self.tun_file_spin = Gtk.SpinButton.new_with_range(0, 65535, 1)
        self.tun_file_spin.set_width_chars(7)
        self.tun_file_spin.set_value(tunnel_mod.DEFAULT_FILE_PORT)
        self.tun_file_spin.set_tooltip_text(
            "Public port for the file-drop service when file drop is enabled and a tunnel is active "
            "(0 = 5902 default)"
        )
        grid_row.pack_start(self.tun_file_spin, False, False, 0)
        form.pack_start(grid_row, False, False, 0)

        grid_row = make_row(10)
        grid_row.pack_start(make_label("Transport:", "body"), False, False, 0)
        self.tun_transport_combo = Gtk.ComboBoxText.new()
        self.tun_transport_combo.append("noise", "Noise (encrypted, recommended)")
        self.tun_transport_combo.append("tcp", "TCP (token only; VNC TLS still end-to-end)")
        self.tun_transport_combo.set_active_id("noise")
        grid_row.pack_start(self.tun_transport_combo, False, False, 0)
        form.pack_start(grid_row, False, False, 0)
        card.pack_start(form, False, False, 0)

        buttons = make_row(8)
        self.tun_apply_btn = make_button("Save settings", "primary", self.apply_tunnel_settings)
        buttons.pack_start(self.tun_apply_btn, False, False, 0)
        self.tun_start_btn = make_button("Start Tunnel", "success", self.start_tunnel)
        buttons.pack_start(self.tun_start_btn, False, False, 0)
        self.tun_stop_btn = make_button("Stop Tunnel", "ghost", self.stop_tunnel)
        buttons.pack_start(self.tun_stop_btn, False, False, 0)
        self.tun_export_btn = make_button("Export VPS setup", "secondary", self.export_vps_setup)
        buttons.pack_start(self.tun_export_btn, False, False, 0)
        self.tun_log_btn = make_button("Show tunnel log", "ghost", self.show_tunnel_log)
        buttons.pack_start(self.tun_log_btn, False, False, 0)
        self._dynamic["tun_export_btn"] = self.tun_export_btn
        self._dynamic["tun_start_btn"] = self.tun_start_btn
        self._dynamic["tun_stop_btn"] = self.tun_stop_btn
        self._dynamic["tun_log_btn"] = self.tun_log_btn
        self._dynamic["tun_apply_btn"] = self.tun_apply_btn
        card.pack_start(buttons, False, False, 0)

        self._dynamic["tun_status_label"] = make_label("", "body", wrap=True)
        card.pack_start(self._dynamic["tun_status_label"], False, False, 0)
        card.pack_start(
            make_label(
                "The exported server.toml contains the tunnel's server private key — "
                "copy it to the VPS over SSH only, never over plain channels. "
                "The tunnel carries raw TCP; VNC TLS (TLSVnc/TLSPlain) stays end-to-end. "
                "When file drop is enabled, the exported configs also include a "
                "file-drop service on the public file port.",
                "muted",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        return card

    def _on_tunnel_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        if self._updating:
            return
        cfg = self.config.tunnel_config()
        if switch.get_active() and not cfg.server_host:
            self._updating = True
            switch.set_active(False)
            self._updating = False
            show_error_dialog(
                self,
                "VPS host required",
                "Enter your VPS host (or IP) before enabling the tunnel.",
            )
            return
        cfg.enabled = switch.get_active()
        if not cfg.enabled:
            self.tunnel_proc.stop()
        self.config.save_tunnel_config(cfg)
        audit.record(self.config.dir, "tunnel_enabled_changed", "on" if cfg.enabled else "off")
        self.refresh()
        self.show_toast("Remote access enabled" if cfg.enabled else "Remote access disabled")

    def _collect_tunnel_cfg(self) -> tunnel_mod.TunnelConfig:
        cfg = self.config.tunnel_config()
        cfg.enabled = self._dynamic["tun_toggle"].get_active()
        cfg.server_host = self._dynamic["tun_host_entry"].get_text().strip()
        cfg.server_port = int(self._dynamic["tun_ctrl_spin"].get_value())
        cfg.public_port = int(self._dynamic["tun_pub_spin"].get_value())
        cfg.file_port = int(self.tun_file_spin.get_value())
        cfg.transport = (
            "noise"
            if self._dynamic["tun_transport_combo"].get_active_id() == "noise"
            else "tcp"
        )
        return cfg

    def _sync_tunnel_widgets(self) -> None:
        cfg = self.config.tunnel_config()
        self._updating = True
        try:
            self.tun_host_entry.set_text(cfg.server_host)
            self.tun_ctrl_spin.set_value(cfg.server_port)
            self.tun_pub_spin.set_value(cfg.public_port)
            self.tun_file_spin.set_value(cfg.file_port or tunnel_mod.DEFAULT_FILE_PORT)
            self.tun_transport_combo.set_active_id(cfg.transport)
            self.tunnel_toggle.set_active(cfg.enabled)
        finally:
            self._updating = False

    def apply_tunnel_settings(self) -> None:
        cfg = self._collect_tunnel_cfg()
        if cfg.enabled and not cfg.server_host:
            show_error_dialog(
                self,
                "Invalid tunnel settings",
                "Enter the VPS host (or IP).",
            )
            return
        try:
            cfg.ensure_keys()
        except RuntimeError as exc:
            show_error_dialog(self, "Tunnel setup failed", str(exc))
            return
        try:
            self.config.save_tunnel_config(cfg)
        except OSError as exc:
            show_error_dialog(self, "Could not save tunnel settings", str(exc))
            return
        audit.record(
            self.config.dir,
            "tunnel_config_saved",
            f"enabled={cfg.enabled} transport={cfg.transport} public_port={cfg.public_port}",
        )
        self._tunnel_cfg = cfg
        self.refresh()
        self.show_toast("Tunnel settings saved")

    def start_tunnel(self, silent: bool = False) -> bool:
        cfg = self.config.tunnel_config()
        missing = []
        if cfg.transport == "noise" and not (cfg.token and cfg.server_public_key and cfg.server_private_key):
            missing.append("noise keys/token")
        elif not cfg.token:
            missing.append("token")
        if missing:
            message = "Save your VPS settings first (missing: " + ", ".join(missing) + ")"
            if not silent:
                show_error_dialog(self, "Tunnel not configured", message)
            self.refresh()
            return False
        if not cfg.server_host:
            message = "Enter the VPS host (or IP) and save settings."
            if not silent:
                show_error_dialog(self, "Tunnel not configured", message)
            self.refresh()
            return False
        try:
            filedrop = self.config.filedrop_config()
            client_path, _ = tunnel_mod.write_tunnel_configs(
                cfg, self.config.dir / "tunnel", filedrop
            )
            self.tunnel_proc.start(cfg, client_path)
        except (RuntimeError, OSError) as exc:
            self.tunnel_proc.last_error = str(exc)
            if not silent:
                show_error_dialog(self, "Cannot start tunnel", str(exc))
            self.refresh()
            return False
        audit.record(self.config.dir, "tunnel_started", f"public_port={cfg.public_port}")
        self.refresh()
        if not silent:
            self.show_toast("Tunnel started")
        return True

    def stop_tunnel(self) -> bool:
        self.tunnel_proc.stop()
        audit.record(self.config.dir, "tunnel_stopped")
        self.refresh()
        self.show_toast("Tunnel stopped")
        return False

    def _build_filedrop_card(self) -> Gtk.Box:
        """File drop (draft) card on the Connection page."""
        card = make_card(
            "File drop (draft)",
            "Send files from a draft-compatible viewer into a folder on this machine. "
            "Standard VNC viewers connect but cannot send files.",
        )
        row = make_row(12)
        self.fd_toggle = Gtk.Switch()
        self.fd_toggle.set_valign(Gtk.Align.CENTER)
        self.fd_toggle.connect("notify::active", self._on_filedrop_toggled)
        row.pack_start(self.fd_toggle, False, False, 0)
        self._dynamic["fd_toggle"] = self.fd_toggle
        self._dynamic["fd_status_badge"] = make_badge("Stopped", "muted")
        row.pack_start(self._dynamic["fd_status_badge"], False, False, 0)
        self._dynamic["fd_endpoint_label"] = make_label("—", "mono", selectable=True)
        row.pack_start(self._dynamic["fd_endpoint_label"], True, True, 0)
        card.pack_start(row, False, False, 0)

        token_row = make_row(10)
        token_row.pack_start(make_label("Token:", "body"), False, False, 0)
        self._dynamic["fd_token_label"] = make_label("—", "mono", selectable=True)
        token_row.pack_start(self._dynamic["fd_token_label"], True, True, 0)
        card.pack_start(token_row, False, False, 0)

        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        grid_row = make_row(10)
        grid_row.pack_start(make_label("Port:", "body"), False, False, 0)
        self.fd_port_spin = Gtk.SpinButton.new_with_range(1024, 65535, 1)
        grid_row.pack_start(self.fd_port_spin, False, False, 0)
        grid_row.pack_start(make_label("Policy:", "body"), False, False, 0)
        self.fd_policy_combo = Gtk.ComboBoxText.new()
        self.fd_policy_combo.append("auto", "Auto (save immediately)")
        self.fd_policy_combo.append("ask", "Ask (approve each file)")
        grid_row.pack_start(self.fd_policy_combo, False, False, 0)
        form.pack_start(grid_row, False, False, 0)

        grid_row = make_row(10)
        grid_row.pack_start(make_label("Save folder:", "body"), False, False, 0)
        self.fd_target_entry = Gtk.Entry()
        self.fd_target_entry.set_placeholder_text("~/Downloads")
        self.fd_target_entry.set_width_chars(40)
        grid_row.pack_start(self.fd_target_entry, True, True, 0)
        form.pack_start(grid_row, False, False, 0)
        card.pack_start(form, False, False, 0)

        buttons = make_row(8)
        self.fd_save_btn = make_button(
            "Save settings", "primary", self.apply_filedrop_settings
        )
        buttons.pack_start(self.fd_save_btn, False, False, 0)
        self.fd_start_btn = make_button("Start", "success", self.start_filedrop)
        buttons.pack_start(self.fd_start_btn, False, False, 0)
        self.fd_stop_btn = make_button("Stop", "ghost", self.stop_filedrop)
        buttons.pack_start(self.fd_stop_btn, False, False, 0)
        self.fd_refresh_btn = make_button(
            "Refresh received", "ghost", self.refresh_filedrop_received
        )
        buttons.pack_start(self.fd_refresh_btn, False, False, 0)
        self._dynamic["fd_save_btn"] = self.fd_save_btn
        self._dynamic["fd_start_btn"] = self.fd_start_btn
        self._dynamic["fd_stop_btn"] = self.fd_stop_btn
        self._dynamic["fd_refresh_btn"] = self.fd_refresh_btn
        card.pack_start(buttons, False, False, 0)

        self._dynamic["fd_status_label"] = make_label("", "body", wrap=True)
        card.pack_start(self._dynamic["fd_status_label"], False, False, 0)

        received_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        received_box.pack_start(make_label("Received files", "body"), False, False, 0)
        self.fd_received_view = Gtk.TextView()
        self.fd_received_view.set_editable(False)
        self.fd_received_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.fd_received_view.set_monospace(True)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_size_request(-1, 110)
        scroll.add(self.fd_received_view)
        received_box.pack_start(scroll, True, True, 0)
        card.pack_start(received_box, False, False, 0)
        self._dynamic["fd_received_view"] = self.fd_received_view

        card.pack_start(
            make_label(
                "File drop needs a draft-compatible viewer. Standard clients "
                "(TigerVNC Viewer, Remmina, etc.) connect but do not support it — "
                "drag-and-drop does not work with them.",
                "muted",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        return card

    def _on_filedrop_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        if self._updating:
            return
        cfg = self._collect_filedrop_cfg()
        if cfg["enabled"] and not cfg["token"]:
            cfg["token"] = secrets.token_urlsafe(24)
        try:
            self.config.save_filedrop(cfg)
        except OSError as exc:
            self._updating = True
            try:
                self._dynamic["fd_toggle"].set_active(not cfg["enabled"])
            finally:
                self._updating = False
            show_error_dialog(self, "Could not save file-drop settings", str(exc))
            return
        audit.record(
            self.config.dir,
            "filedrop_enabled_changed",
            "on" if cfg["enabled"] else "off",
        )
        self.refresh()
        self._update_filedrop_ui()
        if cfg["enabled"] and self.engine.is_running() and not self.filedrop_proc.running:
            self.start_filedrop(silent=True)
        self.show_toast(
            "File drop enabled" if cfg["enabled"] else "File drop disabled"
        )

    def _collect_filedrop_cfg(self) -> dict:
        cfg = self.config.filedrop_config()
        cfg["enabled"] = self._dynamic["fd_toggle"].get_active()
        cfg["port"] = int(self.fd_port_spin.get_value())
        cfg["target_dir"] = self.fd_target_entry.get_text().strip()
        cfg["policy"] = (
            "ask"
            if self.fd_policy_combo.get_active_id() == "ask"
            else "auto"
        )
        return cfg

    def _sync_filedrop_widgets(self) -> None:
        cfg = self.config.filedrop_config()
        self._updating = True
        try:
            self._dynamic["fd_toggle"].set_active(cfg["enabled"])
            self.fd_port_spin.set_value(cfg["port"])
            self.fd_target_entry.set_text(cfg["target_dir"])
            self.fd_policy_combo.set_active_id(
                "ask" if cfg["policy"] == "ask" else "auto"
            )
        finally:
            self._updating = False

    def apply_filedrop_settings(self) -> None:
        cfg = self._collect_filedrop_cfg()
        target = Path(cfg["target_dir"]).expanduser()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            show_error_dialog(self, "Invalid save folder", str(exc))
            return
        cfg["target_dir"] = str(target)
        was_running = self.filedrop_proc.running
        if was_running:
            self.filedrop_proc.stop()
        try:
            self.config.save_filedrop(cfg)
        except OSError as exc:
            show_error_dialog(self, "Could not save file-drop settings", str(exc))
            return
        if was_running and cfg["enabled"]:
            if not self.filedrop_proc.start(cfg):
                show_error_dialog(
                    self,
                    "Cannot restart file drop",
                    self.filedrop_proc.last_error or "Unknown error",
                )
        audit.record(
            self.config.dir,
            "filedrop_settings_saved",
            f"port={cfg['port']} policy={cfg['policy']} target={cfg['target_dir']}",
        )
        self._sync_filedrop_widgets()
        self.refresh()
        self._update_filedrop_ui()
        self.show_toast("File drop settings saved")

    def start_filedrop(self, silent: bool = False) -> bool:
        cfg = self.config.filedrop_config()
        if not cfg["enabled"]:
            if not silent:
                show_error_dialog(
                    self,
                    "File drop disabled",
                    "Enable file drop in the File drop card first.",
                )
            self.refresh()
            return False
        if self.filedrop_proc.running:
            self.refresh()
            return True
        if not self.filedrop_proc.start(cfg):
            if not silent:
                show_error_dialog(
                    self,
                    "Cannot start file drop",
                    self.filedrop_proc.last_error or "Unknown error",
                )
            self.refresh()
            self._update_filedrop_ui()
            return False
        audit.record(
            self.config.dir,
            "filedrop_started",
            f"port={cfg['port']} policy={cfg['policy']}",
        )
        self.refresh()
        self._update_filedrop_ui()
        if not silent:
            self.show_toast("File drop started")
        return True

    def stop_filedrop(self, silent: bool = False) -> bool:
        if not self.filedrop_proc.running:
            self.refresh()
            return False
        self.filedrop_proc.stop()
        audit.record(self.config.dir, "filedrop_stopped")
        self.refresh()
        self._update_filedrop_ui()
        if not silent:
            self.show_toast("File drop stopped")
        return False

    def refresh_filedrop_received(self) -> None:
        self._update_filedrop_ui()
        self.show_toast("Received file list refreshed")

    def _update_filedrop_ui(self) -> None:
        cfg = self.config.filedrop_config()
        url = f"https://127.0.0.1:{cfg['port']}/"
        self._dynamic["fd_endpoint_label"].set_text(url)
        self._dynamic["fd_token_label"].set_text(cfg["token"] or "—")
        badge = self._dynamic["fd_status_badge"]
        if self.filedrop_proc.running:
            set_badge(badge, "Running", "success")
            self._dynamic["fd_status_label"].set_text(
                f"Listening on {url} — saving to {cfg['target_dir']} "
                f"({len(self.filedrop_proc.received)} received)."
            )
        elif self.filedrop_proc.last_error:
            set_badge(badge, "Error", "error")
            self._dynamic["fd_status_label"].set_text(self.filedrop_proc.last_error)
        else:
            set_badge(badge, "Stopped", "muted")
            self._dynamic["fd_status_label"].set_text(
                f"File drop {'enabled' if cfg['enabled'] else 'disabled'} — "
                f"press Start to listen on {url}."
            )
        lines = []
        for item in self.filedrop_proc.received:
            lines.append(
                f"{item.get('name', '?')} — {int(item.get('size', 0))} bytes — "
                f"{str(item.get('sha256', ''))[:16]}…"
            )
        text = "\n".join(lines) if lines else "No files received yet."
        view = self._dynamic["fd_received_view"]
        buffer = view.get_buffer()
        current = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        if current != text:
            buffer.set_text(text)

    def _ask_filedrop(self, entry: dict) -> bool:
        """Ask the user about one incoming file (blocks the HTTP thread)."""
        decision = {"ok": False}
        done = threading.Event()

        def _show() -> None:
            dialog = Gtk.Dialog(title="Incoming file", transient_for=self, modal=True)
            dialog.add_button("Reject", Gtk.ResponseType.NO)
            dialog.add_button("Approve", Gtk.ResponseType.YES)
            content = dialog.get_content_area()
            content.pack_start(
                make_label(
                    f"{entry.get('name', 'file')} "
                    f"({int(entry.get('size', 0))} bytes) wants to be saved to "
                    f"{self.config.filedrop_config()['target_dir']}",
                    "body",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
            content.pack_start(
                make_label(
                    f"SHA-256 {str(entry.get('sha256', ''))[:32]}…",
                    "mono",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
            dialog.show_all()
            response = dialog.run()
            dialog.destroy()
            decision["ok"] = response == Gtk.ResponseType.YES
            done.set()

        GLib.idle_add(_show)
        return done.wait(300)

    def _readonly_text_view(self, text: str) -> Gtk.ScrolledWindow:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.override_font(Pango.FontDescription("monospace 9"))
        view.get_buffer().set_text(text)
        scroll.add(view)
        return scroll

    def _build_vps_export_dialog(self) -> Gtk.Dialog:
        cfg = self.config.tunnel_config()
        filedrop = self.config.filedrop_config()
        try:
            tunnel_mod.write_tunnel_configs(cfg, self.config.dir / "tunnel", filedrop)
        except OSError:
            pass
        dialog = Gtk.Dialog(title="Export VPS setup", transient_for=self, modal=True)
        dialog.set_default_size(700, 600)
        content = dialog.get_content_area()
        content.get_style_context().add_class("dialog-body")
        content.set_spacing(10)
        content.set_border_width(18)
        content.pack_start(
            make_label(
                "Copy these files to your VPS and start the rathole server there. "
                "server.toml contains the tunnel's server private key — paste it over SSH only.",
                "dialog-text",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        server_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        server_box.pack_start(make_label("server.toml (runs on the VPS)", "dialog-title"), False, False, 0)
        server_box.pack_start(
            self._readonly_text_view(tunnel_mod.build_server_config(cfg, filedrop)), True, True, 0
        )
        server_row = make_row(8)
        server_row.pack_start(
            make_button(
                "Copy server.toml",
                "secondary",
                lambda: self.copy_text(tunnel_mod.build_server_config(cfg, filedrop), "server.toml"),
            ),
            False,
            False,
            0,
        )
        server_box.pack_start(server_row, False, False, 0)
        content.pack_start(server_box, True, True, 0)

        unit_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        unit_box.pack_start(make_label("rathole.service (systemd unit)", "dialog-title"), False, False, 0)
        unit_box.pack_start(
            self._readonly_text_view(tunnel_mod.build_systemd_unit(cfg)), True, True, 0
        )
        unit_row = make_row(8)
        unit_row.pack_start(
            make_button(
                "Copy unit",
                "secondary",
                lambda: self.copy_text(tunnel_mod.build_systemd_unit(cfg), "systemd unit"),
            ),
            False,
            False,
            0,
        )
        unit_box.pack_start(unit_row, False, False, 0)
        content.pack_start(unit_box, True, True, 0)

        content.pack_start(
            make_label(
                "On the VPS: install rathole, save server.toml to /etc/freevnc-server/server.toml, "
                "then: sudo cp rathole.service /etc/systemd/system/ && sudo systemctl daemon-reload "
                "&& sudo systemctl enable --now rathole",
                "muted",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        return dialog

    def export_vps_setup(self) -> None:
        dialog = self._build_vps_export_dialog()
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def show_tunnel_log(self) -> None:
        dialog = Gtk.Dialog(title="Tunnel log", transient_for=self, modal=True)
        dialog.set_default_size(640, 420)
        content = dialog.get_content_area()
        content.get_style_context().add_class("dialog-body")
        content.set_spacing(10)
        content.set_border_width(18)
        content.pack_start(make_label("rathole client log (no secrets are logged)", "dialog-title"), False, False, 0)
        content.pack_start(self._readonly_text_view(self.tunnel_proc.tail_log(300) or "No tunnel log yet."), True, True, 0)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def _build_authentication_page(self) -> Gtk.Box:
        page = self._new_page()

        note = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        note.get_style_context().add_class("banner-info")
        note.pack_start(
            make_label(
                "No RealVNC account is needed. FreeVNC uses local credentials only: the app master "
                "password (TLSVnc up to 8 chars, or TLSPlain with username master for 9–128 chars) "
                "and optionally your Linux account password via PAM (TLSPlain).",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(note, False, False, 0)

        master_card = make_card(
            "Master password",
            "1–8 characters use TigerVNC TLSVnc (no username prompt). 9–128 characters use "
            "VeNCrypt TLSPlain with username master and require the bundled AppImage.",
        )
        cur_row = make_row(10)
        cur_row.pack_start(make_label("Current password:", "body"), False, False, 0)
        self._dynamic["auth_current_label"] = make_label("••••••••", "mono", selectable=True)
        cur_row.pack_start(self._dynamic["auth_current_label"], False, False, 0)
        self._auth_reveal_btn = make_button(
            "Reveal", "ghost", self.toggle_auth_password_visibility
        )
        cur_row.pack_start(self._auth_reveal_btn, False, False, 0)
        cur_row.pack_start(
            make_button("Copy", "ghost", self.copy_master_password), False, False, 0
        )
        master_card.pack_start(cur_row, False, False, 0)

        new_row = make_row(10)
        self.master_entry = Gtk.Entry()
        self.master_entry.set_placeholder_text("New master password (1–128 characters)")
        self.master_entry.set_max_length(MAX_MASTER_PASSWORD_LEN)
        self.master_entry.set_visibility(False)
        self.master_entry.set_width_chars(28)
        new_row.pack_start(self.master_entry, False, False, 0)
        new_row.pack_start(
            make_button("Save Master Password", "primary", self.save_master_password),
            False,
            False,
            0,
        )
        new_row.pack_start(
            make_button("Show/Hide", "ghost", self.toggle_entry_visibility), False, False, 0
        )
        master_card.pack_start(new_row, False, False, 0)
        master_card.pack_start(
            make_label(
                "The password is stored in the OS keyring (Secret Service) when available, otherwise in "
                "the local app config (0600). Short passwords use TigerVNC's 8-character password file; "
                "long passwords are stored only as a 0600 SHA-512 hash (master.passwd).",
                "muted",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(master_card, False, False, 0)

        system_card = make_card(
            "Linux $USER password (PAM)",
            "Toggle on to let TigerVNC TLSPlain verify the server account's Linux password.",
        )
        switch_row = make_row(12)
        self.auth_switch = Gtk.Switch()
        self.auth_switch.set_valign(Gtk.Align.CENTER)
        self.auth_switch.connect("notify::active", self._on_auth_switch_toggled)
        switch_row.pack_start(self.auth_switch, False, False, 0)
        self._dynamic["auth_switch_state"] = make_label("Off — master password only", "body")
        switch_row.pack_start(self._dynamic["auth_switch_state"], False, False, 0)
        system_card.pack_start(switch_row, False, False, 0)
        self._dynamic["auth_pam_label"] = make_label("", "muted", wrap=True)
        system_card.pack_start(self._dynamic["auth_pam_label"], False, False, 0)
        self._dynamic["auth_user_label"] = make_label("", "muted", wrap=True)
        system_card.pack_start(self._dynamic["auth_user_label"], False, False, 0)
        system_card.pack_start(
            make_label(
                "When enabled, the server offers TLSPlain plus TLSVnc. TigerVNC Viewer prefers TLSPlain "
                "and prompts for username + Linux password. PAM validates the login; no password is stored by FreeVNC.",
                "body",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(system_card, False, False, 0)

        compat_card = make_card("Client notes")
        compat_card.pack_start(
            make_label(
                "• TigerVNC Viewer 1.12+ supports VeNCrypt TLSVnc and TLSPlain out of the box.\n"
                "• macOS Screen Sharing uses classic VncAuth (not TLSVnc/TLSPlain), so it is not the primary target for this prototype.\n"
                "• Failed logins are rate-limited by TigerVNC: 5 failures from a host trigger a 30-second blacklist.\n"
                "• Changing authentication mode restarts the server automatically if it is running.",
                "body",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(compat_card, False, False, 0)
        return page

    def _build_network_page(self) -> Gtk.Box:
        page = self._new_page()

        direct = make_card(
            "Direct / LAN connection",
            "Active now — fastest path, no relay in the middle.",
            css="card-hero",
        )
        head = make_row(10)
        self._dynamic["net_addr_label"] = make_label("", "hero-value", selectable=True)
        head.pack_start(self._dynamic["net_addr_label"], True, True, 0)
        head.pack_end(make_badge("Active", "success"), False, False, 0)
        direct.pack_start(head, False, False, 0)
        direct.pack_start(
            make_label(
                "Connect with any standard VNC client on the same network using the address above. "
                "TLS encryption and the selected authentication method are always enforced.",
                "body",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        btn_row = make_row(8)
        btn_row.pack_start(
            make_button("Copy LAN Address", "primary", self.copy_primary_address), False, False, 0
        )
        direct.pack_start(btn_row, False, False, 0)
        page.pack_start(direct, False, False, 0)

        scope_card = make_card(
            "Access scope",
            "Control whether other devices on your LAN can reach this server.",
        )
        scope_row = make_row(12)
        self.listen_switch = Gtk.Switch()
        self.listen_switch.set_valign(Gtk.Align.CENTER)
        self.listen_switch.connect("notify::active", self._on_listen_scope_toggled)
        scope_row.pack_start(self.listen_switch, False, False, 0)
        self._dynamic["listen_state_label"] = make_label("On — LAN (all interfaces)", "body")
        scope_row.pack_start(self._dynamic["listen_state_label"], False, False, 0)
        scope_card.pack_start(scope_row, False, False, 0)
        self._dynamic["listen_help_label"] = make_label("LAN access is enabled.", "muted", wrap=True)
        scope_card.pack_start(self._dynamic["listen_help_label"], False, False, 0)
        page.pack_start(scope_card, False, False, 0)

        firewall_card = make_card(
            "Firewall",
            "Detects ufw/firewalld and gives a copyable allow-port command. FreeVNC never runs sudo.",
        )
        self._dynamic["firewall_label"] = make_label(
            "Not checked yet. Click Check Firewall.", "body", wrap=True, selectable=True
        )
        firewall_card.pack_start(self._dynamic["firewall_label"], False, False, 0)
        firewall_row = make_row(8)
        firewall_row.pack_start(
            make_button("Check Firewall", "secondary", self.refresh_firewall), False, False, 0
        )
        firewall_row.pack_start(
            make_button("Copy Firewall Command", "ghost", self.copy_firewall_command),
            False,
            False,
            0,
        )
        firewall_card.pack_start(firewall_row, False, False, 0)
        page.pack_start(firewall_card, False, False, 0)

        page.pack_start(make_label("REMOTE ACCESS", "section-title"), False, False, 0)
        page.pack_start(self._build_tunnel_summary_card(), False, False, 0)
        for fid in ("mesh_network", "code_connect"):
            page.pack_start(self._build_coming_soon_card(fid), False, False, 0)

        why = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        why.get_style_context().add_class("banner-info")
        why.pack_start(
            make_label(
                "Why is internet access not automatic yet? Prebuilt VNC clients cannot speak a custom "
                "tunnel protocol. Remote access needs a relay VPS (server connects outbound, relay exposes "
                "a public VNC endpoint) or a companion client app with embedded WireGuard mesh. Those "
                "backends are marked Coming Soon in this prototype.",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(why, False, False, 0)
        return page

    def _build_tunnel_summary_card(self) -> Gtk.Box:
        """Compact tunnel summary on the Network page."""
        card = make_card("Remote access tunnel", "Outbound tunnel to your VPS relay (rathole).")
        row = make_row(10)
        self._dynamic["tun_net_badge"] = make_badge("Disabled", "muted")
        row.pack_start(self._dynamic["tun_net_badge"], False, False, 0)
        self._dynamic["tun_net_status"] = make_label("", "body", wrap=True)
        row.pack_start(self._dynamic["tun_net_status"], True, True, 0)
        card.pack_start(row, False, False, 0)
        row2 = make_row(8)
        row2.pack_start(
            make_button(
                "Open Remote access",
                "secondary",
                lambda: self.show_page("connection"),
            ),
            False,
            False,
            0,
        )
        card.pack_start(row2, False, False, 0)
        return card

    def _refresh_tunnel_widgets(self) -> None:
        cfg = self.config.tunnel_config()
        self._tunnel_cfg = cfg
        running = self.tunnel_proc.is_running()
        badge = self._dynamic.get("tun_status_badge")
        if badge is not None:
            if not cfg.enabled:
                set_badge(badge, "Disabled", "muted")
            elif running:
                set_badge(badge, "Connected", "success")
            elif self.tunnel_proc.last_error:
                set_badge(badge, "Error", "warning")
            else:
                set_badge(badge, "Stopped", "muted")
        endpoint = self._dynamic.get("tun_endpoint_label")
        if endpoint is not None:
            endpoint.set_text(
                f"{cfg.server_host}:{cfg.public_port}" if (cfg.enabled and running) else "—"
            )
        status = self._dynamic.get("tun_status_label")
        if status is not None:
            if not cfg.enabled:
                text = "Tunnel disabled."
            elif running:
                text = "Connected — clients reach this desktop at the public address above."
            elif self.tunnel_proc.last_error:
                text = f"Error: {self.tunnel_proc.last_error}"
            else:
                text = "Stopped. Press Start Tunnel to connect out to your VPS."
            status.set_text(text)
        net_badge = self._dynamic.get("tun_net_badge")
        if net_badge is not None:
            if cfg.enabled and running:
                set_badge(net_badge, "Connected", "success")
            elif cfg.enabled:
                set_badge(net_badge, "Stopped", "muted")
            else:
                set_badge(net_badge, "Disabled", "muted")
        net_status = self._dynamic.get("tun_net_status")
        if net_status is not None:
            if not cfg.enabled:
                net_status.set_text("Disabled.")
            elif running:
                net_status.set_text(f"Connected — public endpoint {cfg.server_host}:{cfg.public_port}")
            elif self.tunnel_proc.last_error:
                net_status.set_text(f"Error: {self.tunnel_proc.last_error}")
            else:
                net_status.set_text("Stopped.")

    def _sync_tunnel_after_vnc_change(self) -> None:
        """Re-point the tunnel at the current VNC port when the server port changes."""
        cfg = self.config.tunnel_config()
        if not cfg.enabled or not self.tunnel_proc.is_running():
            return
        self.tunnel_proc.stop()
        self.start_tunnel(silent=True)

    def _build_coming_soon_card(self, feature_id: str) -> Gtk.Box:
        feature = get_feature(feature_id)
        if feature is None:
            return make_card("Coming Soon")
        card = make_card(
            f"{feature.icon}  {feature.title}",
            feature.description,
            css="card-coming",
        )
        row = make_row(8)
        row.pack_start(make_badge("Coming Soon", "warning"), False, False, 0)
        row.pack_end(
            make_button(
                "Coming Soon",
                "coming",
                lambda _b=None, fid=feature_id: self.open_coming_soon(fid),
            ),
            False,
            False,
            0,
        )
        card.pack_start(row, False, False, 0)
        return card

    def _build_clipboard_card(self) -> Gtk.Box:
        feature = get_feature("clipboard_sync")
        if feature is None:
            return self._build_coming_soon_card("clipboard_sync")
        session = detect_session()
        state = clipboard_state(session)
        badge_text = str(state["badge"])
        card = make_card(f"{feature.icon}  {feature.title}", feature.description, css="card")

        badge_row = make_row(8)
        badge = make_badge(
            badge_text,
            "success" if badge_text == "Active (X11)" else "warning",
        )
        self._dynamic["clipboard_badge_label"] = badge
        badge_row.pack_start(badge, False, False, 0)
        card.pack_start(badge_row, False, False, 0)

        self._dynamic["clipboard_status_label"] = make_label(
            str(state["status"]), "body", wrap=True
        )
        card.pack_start(self._dynamic["clipboard_status_label"], False, False, 0)
        self._dynamic["clipboard_engine_label"] = make_label(
            str(state["engine"]), "muted", wrap=True
        )
        card.pack_start(self._dynamic["clipboard_engine_label"], False, False, 0)

        if state["test_button"]:
            self._dynamic["clipboard_test_button"] = make_button(
                "Copy test text", "primary", self.copy_clipboard_test_text
            )
            card.pack_start(self._dynamic["clipboard_test_button"], False, False, 0)
        else:
            self._dynamic["clipboard_test_button"] = None

        card.pack_start(make_label(str(state["howto"]), "muted", wrap=True), False, False, 0)
        card.pack_start(
            make_label(
                "Limits: text only (no images/files), about 256 KiB per update, "
                "and the VNC client must have clipboard sync enabled.",
                "muted",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        return card

    def _build_display_page(self) -> Gtk.Box:
        page = self._new_page()
        session_card = make_card("Display session", "Detection runs automatically.")
        head = make_row(10)
        self._dynamic["display_type_label"] = make_label("—", "hero-value")
        head.pack_start(self._dynamic["display_type_label"], True, True, 0)
        self._dynamic["display_status_badge"] = make_badge("Checking", "muted")
        head.pack_end(self._dynamic["display_status_badge"], False, False, 0)
        session_card.pack_start(head, False, False, 0)
        self._dynamic["display_value_label"] = make_label("DISPLAY: —", "mono")
        session_card.pack_start(self._dynamic["display_value_label"], False, False, 0)
        self._dynamic["display_message_label"] = make_label("", "body", wrap=True)
        session_card.pack_start(self._dynamic["display_message_label"], False, False, 0)
        page.pack_start(session_card, False, False, 0)

        monitors_card = make_card(
            "Display monitors",
            "X11: reported by xrandr. Wayland: capture and monitor choice are managed by the desktop.",
        )
        self._dynamic["monitors_label"] = make_label("Not checked yet.", "mono", wrap=True, selectable=True)
        monitors_card.pack_start(self._dynamic["monitors_label"], False, False, 0)
        monitors_card.pack_start(
            make_button("Refresh Monitors", "secondary", self.refresh_monitors), False, False, 0
        )
        page.pack_start(monitors_card, False, False, 0)

        page.pack_start(make_label("DISPLAY BACKENDS", "section-title"), False, False, 0)
        wayland = get_feature("wayland")
        if wayland is not None:
            wayland_card = make_card(
                f"{wayland.icon}  {wayland.title}",
                wayland.description,
            )
            wayland_row = make_row(8)
            wayland_row.pack_start(make_badge("Active", "success"), False, False, 0)
            wayland_card.pack_start(wayland_row, False, False, 0)
            wayland_card.pack_start(
                make_label(
                    "Activated automatically on Wayland sessions. On GNOME/KDE approve the desktop "
                    "screen-sharing prompt when the first VNC viewer connects.",
                    "muted",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
            page.pack_start(wayland_card, False, False, 0)
        for fid in ("multi_monitor",):
            page.pack_start(self._build_coming_soon_card(fid), False, False, 0)
        return page

    def _build_sessions_page(self) -> Gtk.Box:
        page = self._new_page()
        banner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        banner.get_style_context().add_class("banner-info")
        banner.pack_start(
            make_label(
                "These session and viewer features are on the roadmap. Clipboard sync is active "
                "on X11 (TigerVNC handles it); the rest open the shared Coming Soon dialog. "
                "Core remote desktop itself is handled by TigerVNC (screen, mouse, keyboard).",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(banner, False, False, 0)
        for feature in FEATURES:
            if feature.category in ("session", "remote") or feature.id in (
                "permissions",
                "mobile_client",
            ):
                if feature.id == "clipboard_sync":
                    page.pack_start(self._build_clipboard_card(), False, False, 0)
                else:
                    page.pack_start(self._build_coming_soon_card(feature.id), False, False, 0)
        return page

    def _build_logs_page(self) -> Gtk.Box:
        page = self._new_page()
        card = make_card("Server log", "Latest TigerVNC and app messages.")
        self._dynamic["log_path_label"] = make_label("", "muted", wrap=True, selectable=True)
        card.pack_start(self._dynamic["log_path_label"], False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(360)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.override_font(Pango.FontDescription("monospace 10"))
        scroll.add(self.log_view)
        card.pack_start(scroll, True, True, 0)
        row = make_row(8)
        row.pack_start(make_button("Refresh", "secondary", self.refresh_logs), False, False, 0)
        row.pack_start(make_button("Clear Log", "ghost", self.clear_logs), False, False, 0)
        row.pack_start(make_button("Copy Log", "ghost", self.copy_log), False, False, 0)
        card.pack_start(row, False, False, 0)
        page.pack_start(card, True, True, 0)

        audit_card = make_card(
            "Audit log",
            "Security-relevant events (server start/stop, auth and settings changes). Passwords are never recorded.",
        )
        self._dynamic["audit_path_label"] = make_label("", "muted", wrap=True, selectable=True)
        audit_card.pack_start(self._dynamic["audit_path_label"], False, False, 0)
        audit_scroll = Gtk.ScrolledWindow()
        audit_scroll.set_min_content_height(150)
        audit_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.audit_view = Gtk.TextView()
        self.audit_view.set_editable(False)
        self.audit_view.set_cursor_visible(False)
        self.audit_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.audit_view.override_font(Pango.FontDescription("monospace 9"))
        audit_scroll.add(self.audit_view)
        audit_card.pack_start(audit_scroll, True, True, 0)
        audit_row = make_row(8)
        audit_row.pack_start(make_button("Refresh Audit", "secondary", self.refresh_audit), False, False, 0)
        audit_row.pack_start(make_button("Clear Audit", "ghost", self.clear_audit), False, False, 0)
        audit_row.pack_start(make_button("Copy Audit", "ghost", self.copy_audit), False, False, 0)
        audit_card.pack_start(audit_row, False, False, 0)
        page.pack_start(audit_card, False, False, 0)
        return page

    def _build_settings_page(self) -> Gtk.Box:
        page = self._new_page()
        startup = make_card("Startup")
        row1 = make_row(12)
        self.autostart_switch = Gtk.Switch()
        self.autostart_switch.set_valign(Gtk.Align.CENTER)
        self.autostart_switch.set_active(autostart_enabled())
        self.autostart_switch.connect("notify::active", self._on_autostart_toggled)
        row1.pack_start(self.autostart_switch, False, False, 0)
        row1.pack_start(make_label("Start FreeVNC Server automatically at login (XDG autostart)", "body"), True, True, 0)
        startup.pack_start(row1, False, False, 0)

        row2 = make_row(12)
        self.start_on_launch_switch = Gtk.Switch()
        self.start_on_launch_switch.set_valign(Gtk.Align.CENTER)
        self.start_on_launch_switch.set_active(bool(self.config.get("start_on_launch", False)))
        self.start_on_launch_switch.connect("notify::active", self._on_start_on_launch_toggled)
        row2.pack_start(self.start_on_launch_switch, False, False, 0)
        row2.pack_start(make_label("Start the VNC server immediately when the app opens", "body"), True, True, 0)
        startup.pack_start(row2, False, False, 0)
        page.pack_start(startup, False, False, 0)

        config_card = make_card("Configuration & reset")
        self._dynamic["settings_path_label"] = make_label(str(self.config.dir), "mono", wrap=True, selectable=True)
        config_card.pack_start(self._dynamic["settings_path_label"], False, False, 0)
        row3 = make_row(8)
        row3.pack_start(make_button("Open Config Folder", "secondary", self.open_config_folder), False, False, 0)
        row3.pack_start(make_button("Reset Settings", "danger", self.reset_settings_dialog), False, False, 0)
        config_card.pack_start(row3, False, False, 0)
        page.pack_start(config_card, False, False, 0)

        diag_card = make_card("Engine diagnostics")
        self._dynamic["diag_label"] = make_label("", "mono", wrap=True, selectable=True)
        diag_card.pack_start(self._dynamic["diag_label"], False, False, 0)
        page.pack_start(diag_card, False, False, 0)
        return page

    def _build_about_page(self) -> Gtk.Box:
        page = self._new_page()
        hero = make_card(css="card-hero")
        hero.pack_start(make_label(APP_NAME, "hero-title"), False, False, 0)
        row = make_row(8)
        row.pack_start(make_badge(f"v{__version__} Prototype", "info"), False, False, 0)
        row.pack_start(make_badge("X11 + Wayland • TigerVNC", "success"), False, False, 0)
        row.pack_start(make_badge("No account", "muted"), False, False, 0)
        hero.pack_start(row, False, False, 0)
        hero.pack_start(
            make_label(
                "FreeVNC Server is an independent clean-room prototype built on the open-source "
                "TigerVNC engine. It does not contain RealVNC code, assets, cloud endpoints, or licensing.",
                "body",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(hero, False, False, 0)

        engine_card = make_card("Engine")
        engine_card.pack_start(
            make_label(
                "Screen capture, input injection, RFB protocol, TLS/VeNCrypt and PAM authentication are "
                "provided by TigerVNC (x0vncserver on X11, w0vncserver on Wayland). FreeVNC adds zero-config lifecycle management, local "
                "TLS setup, credential handling, UI, and a preview of the product roadmap.",
                "body",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(engine_card, False, False, 0)

        buttons = make_row(8)
        buttons.pack_start(make_button("Licenses & Notices", "secondary", self.show_licenses_dialog), False, False, 0)
        buttons.pack_start(
            make_button("Check for Updates", "coming", lambda: self.open_coming_soon_feature("Auto-updates", "Update checking and signed self-update will be added in a future build.")),
            False,
            False,
            0,
        )
        buttons.pack_start(
            make_button("Mobile/Windows Client", "coming", lambda: self.open_coming_soon("mobile_client")),
            False,
            False,
            0,
        )
        page.pack_start(buttons, False, False, 0)

        docs_card = make_card("Documentation")
        docs_card.pack_start(
            make_label(
                "Project docs live in docs/: PROJECT_GOALS, REQUIREMENTS, ARCHITECTURE, UI_SPEC, "
                "SECURITY, TESTING, ROADMAP, RESOURCES.",
                "body",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        page.pack_start(docs_card, False, False, 0)
        return page

    # ---------- navigation/ticker ----------
    def show_page(self, key: str) -> None:
        if key not in self._pages:
            return
        self._current_page = key
        self.stack.set_visible_child_name(key)
        for page_key, button in self._nav_buttons.items():
            ctx = button.get_style_context()
            if page_key == key:
                ctx.add_class("nav-active")
            else:
                ctx.remove_class("nav-active")
        title = next((title for page_key, title, _ in PAGE_DEFS if page_key == key), key.title())
        self.page_title_label.set_text(title)
        if key == "display":
            self.refresh_monitors()
        elif key == "logs":
            self.refresh_logs()
            self.refresh_audit()
        elif key == "network":
            self.refresh_firewall()
        if key == "connection":
            self._sync_filedrop_widgets()
            self._sync_tunnel_widgets()
        self.refresh()
        self._update_filedrop_ui()

    def _tick(self) -> bool:
        try:
            self.refresh()
            self._update_filedrop_ui()
            if self._current_page == "logs":
                self.refresh_logs()
                self.refresh_audit()
        except Exception:
            pass
        return True

    def _startup_start(self) -> bool:
        self.start_server()
        return False

    def _on_destroy(self, *_args) -> None:
        try:
            self.tunnel_proc.stop()
        except Exception:
            pass
        try:
            self.filedrop_proc.stop()
        except Exception:
            pass
        try:
            self.engine.stop()
        except Exception:
            pass
        if Gtk.main_level() > 0:
            Gtk.main_quit()

    # ---------- actions ----------
    def refresh(self) -> None:
        session = detect_session()
        running = self.engine.is_running()
        port = int(self.config.get("port", 5900))
        listen_mode = str(self.config.get("listen_mode", "lan") or "lan")
        ips = self._advertised_ips()
        primary = ips[0] if ips else "127.0.0.1"
        conn = connection_string(primary, port)
        auth_mode = self.config.get("auth_mode", "master")
        master_pw = self.config.get_master_password() or ""
        scheme = self.config.master_auth_scheme()
        in_keyring = bool(self.config.get("master_password_in_keyring", False))
        keyring_locked = in_keyring and not master_pw

        # status pill
        ctx = self.status_pill.get_style_context()
        for cls in ("status-running", "status-stopped", "status-error"):
            ctx.remove_class(cls)
        if running:
            self.status_pill.set_text("● Running")
            ctx.add_class("status-running")
        else:
            self.status_pill.set_text("● Stopped")
            ctx.add_class("status-stopped")

        for button in self.start_buttons:
            bctx = button.get_style_context()
            for cls in ("btn-success", "btn-danger"):
                bctx.remove_class(cls)
            if running:
                button.set_label("Stop Server")
                bctx.add_class("btn-danger")
            else:
                button.set_label("Start Server")
                bctx.add_class("btn-success")

        # banner
        banner_box = self._dynamic.get("banner_box")
        banner_label = self._dynamic.get("banner_label")
        if banner_box is not None and banner_label is not None:
            if not session.supported:
                banner_label.set_text(session.message)
                banner_box.set_visible(True)
            else:
                banner_box.set_visible(False)

        # dashboard
        set_badge(self._dynamic["hero_badge"], "Running" if running else "Stopped", "success" if running else "muted")
        self._dynamic["dash_address"].set_text(conn)
        if keyring_locked:
            pw_display = "Unavailable (keyring locked)" if self._password_visible else "••••••••"
        else:
            pw_display = master_pw if self._password_visible else "••••••••"
        self._dynamic["dash_password"].set_text(pw_display)
        if scheme == "hash":
            self._dynamic["dash_password_note"].set_text(
                "Long password: connect with TLSPlain and username master"
            )
        else:
            self._dynamic["dash_password_note"].set_text(
                "TigerVNC TLSVnc password (up to 8 chars)"
            )
        self._dynamic["dash_stat_status"].set_text("Running" if running else "Stopped")
        self._dynamic["dash_stat_clients"].set_text(str(self.engine.client_count()) if running else "0")
        self._dynamic["dash_stat_display"].set_text(session.display or "—")
        self._dynamic["dash_stat_port"].set_text(str(port))
        if auth_mode == "system":
            pam = detect_pam_service() or "unavailable"
            self._dynamic["dash_auth_label"].set_text(
                f"Linux ${current_username()} password via PAM ({pam})"
            )
        elif scheme == "hash":
            self._dynamic["dash_auth_label"].set_text(
                "Master password (TLSPlain, username master)"
            )
        else:
            self._dynamic["dash_auth_label"].set_text("Master password (TLSVnc)")
        scope_label = "Localhost only" if listen_mode == "localhost" else "Direct / LAN"
        self._dynamic["dash_net_label"].set_text(f"{scope_label} • {conn}")

        # connection page
        self._dynamic["conn_primary_label"].set_text(conn)
        if auth_mode == "system":
            auth_summary = "Linux user password (TLSPlain)"
            auth_detail = (
                "Clients choose VeNCrypt TLSPlain with their Linux username + password. "
                + (
                    "The fallback master password uses TLSPlain with username master."
                    if scheme == "hash"
                    else "The fallback master password uses TLSVnc."
                )
            )
        elif scheme == "hash":
            auth_summary = "Master password (TLSPlain, username master)"
            auth_detail = (
                "Clients choose VeNCrypt TLSPlain, enter username master, and the master password."
            )
        else:
            auth_summary = "Master password (TLSVnc)"
            auth_detail = "Clients choose VeNCrypt TLSVnc and enter the master password."
        self._dynamic["conn_summary_label"].set_text(
            f"TigerVNC Viewer → {conn}  •  auth: {auth_summary}  •  listen: {listen_mode}"
        )
        self._dynamic["conn_auth_detail_label"].set_text(auth_detail)
        storage = (
            "Master password storage: OS keyring (Secret Service)."
            if in_keyring
            else "Master password storage: local config.json (0600)."
        )
        if keyring_locked:
            storage += " Keyring entry is currently locked or unavailable; the server can still use the saved password hash."
        self._dynamic["keyring_status_label"].set_text(storage)
        fingerprint = certificate_fingerprint(self.config.tls_dir / "cert.pem")
        self._dynamic["cert_fingerprint_label"].set_text(
            "Certificate SHA-256 fingerprint: " + (fingerprint or "— (generated on first server start)")
        )
        if int(self.port_spin.get_value()) != port:
            self.port_spin.set_value(port)
        sig = (tuple(ips), port, listen_mode)
        if sig != self._addr_sig:
            self._addr_sig = sig
            self._rebuild_address_list(ips, port)

        # authentication page
        self._updating = True
        try:
            self.auth_switch.set_active(auth_mode == "system")
            if self.listen_switch is not None:
                self.listen_switch.set_active(listen_mode != "localhost")
        finally:
            self._updating = False
        if listen_mode == "localhost":
            self._dynamic["listen_state_label"].set_text("Off — localhost only (127.0.0.1)")
            self._dynamic["listen_help_label"].set_text(
                "Only clients on this machine can connect. LAN clients are refused."
            )
        else:
            self._dynamic["listen_state_label"].set_text("On — LAN (all interfaces)")
            self._dynamic["listen_help_label"].set_text(
                "Other devices on your LAN can connect to the address shown above."
            )
        pam = detect_pam_service()
        self.auth_switch.set_sensitive(pam is not None)
        if auth_mode == "system":
            self._dynamic["auth_switch_state"].set_text("On — Linux $USER password enabled")
        else:
            self._dynamic["auth_switch_state"].set_text("Off — master password only")
        if pam:
            self._dynamic["auth_pam_label"].set_text(f"Detected PAM service: {pam}")
        else:
            self._dynamic["auth_pam_label"].set_text(
                "PAM service not found (/etc/pam.d/{tigervnc,vnc,login,system-auth}). "
                "Install TigerVNC PAM service or keep master-password mode."
            )
        self._dynamic["auth_user_label"].set_text(
            f"Authorized Linux user: {current_username()} (via -PlainUsers)"
        )
        if keyring_locked:
            auth_pw = "Unavailable (keyring locked)" if self._auth_password_visible else "••••••••"
        else:
            auth_pw = master_pw if self._auth_password_visible else "••••••••"
        self._dynamic["auth_current_label"].set_text(auth_pw)
        self._auth_reveal_btn.set_label("Hide" if self._auth_password_visible else "Reveal")

        # network page
        self._dynamic["net_addr_label"].set_text(conn)

        # display page
        type_label = {"x11": "X11 session", "wayland": "Wayland session", "none": "No display"}.get(
            session.session_type, session.session_type
        )
        self._dynamic["display_type_label"].set_text(type_label)
        if session.session_type == "wayland":
            self._dynamic["display_value_label"].set_text(
                f"WAYLAND_DISPLAY: {session.display or '—'}"
            )
        else:
            self._dynamic["display_value_label"].set_text(f"DISPLAY: {session.display or '—'}")
        self._dynamic["display_message_label"].set_text(session.message)
        set_badge(
            self._dynamic["display_status_badge"],
            "Supported" if session.supported else "Not supported",
            "success" if session.supported else "warning",
        )

        # logs/settings/about
        self._dynamic["log_path_label"].set_text(str(self.engine.log_file))
        self._dynamic["audit_path_label"].set_text(str(self.config.audit_file))
        self._dynamic["settings_path_label"].set_text(str(self.config.dir))
        diag = self.engine.diagnostics()
        self._dynamic["diag_label"].set_text(
            f"x0vncserver: {diag['x0vncserver'] or 'not found'}\n"
            f"w0vncserver: {diag.get('w0vncserver') or 'not found'}\n"
            f"vncpasswd:   {diag['vncpasswd'] or 'not found'}\n"
            f"openssl:     {diag['openssl'] or 'not found'}\n"
            f"PAM service: {diag['pam_service'] or 'not found'}\n"
            f"auth mode:   {diag['auth_mode']}\n"
            f"listen mode: {diag.get('listen_mode', listen_mode)}\n"
            f"log file:    {self.engine.log_file}"
        )
        self._refresh_tunnel_widgets()

    def _rebuild_address_list(self, ips: list[str], port: int) -> None:
        box = self._dynamic["addr_list_box"]
        for child in list(box.get_children()):
            child.destroy()
        if not ips:
            box.pack_start(
                make_label(
                    "No non-loopback IPv4 address found. The server is reachable at 127.0.0.1 on this machine.",
                    "muted",
                    wrap=True,
                ),
                False,
                False,
                0,
            )
        else:
            for idx, ip in enumerate(ips):
                row = make_row(10)
                text = connection_string(ip, port)
                label = make_label(text, "mono", selectable=True)
                row.pack_start(label, True, True, 0)
                if idx == 0:
                    row.pack_start(make_badge("Primary", "success"), False, False, 0)
                row.pack_start(
                    make_button("Copy", "ghost", lambda t=text: self.copy_text(t, "address")),
                    False,
                    False,
                    0,
                )
                box.pack_start(row, False, False, 0)
        box.show_all()

    def _advertised_ips(self) -> list[str]:
        if str(self.config.get("listen_mode", "lan") or "lan") == "localhost":
            return ["127.0.0.1"]
        return list_local_ipv4()

    def refresh_firewall(self) -> None:
        port = int(self.config.get("port", 5900))
        listen_mode = str(self.config.get("listen_mode", "lan") or "lan")
        info = detect_firewall(port, listen_mode)
        self._firewall_command = info.command
        text = info.summary
        if info.command:
            text += f"\nCommand: {info.command}"
        self._dynamic["firewall_label"].set_text(text)

    def copy_firewall_command(self) -> None:
        if self._firewall_command:
            self.copy_text(self._firewall_command, "firewall command")
        else:
            self.show_toast("No firewall command suggested for this setup")

    def refresh_monitors(self) -> None:
        session = detect_session()
        if session.session_type == "wayland":
            self._dynamic["monitors_label"].set_text(
                "Wayland capture is managed by the desktop portal or compositor; "
                "monitor selection is automatic (multi-monitor selection is Coming Soon)."
            )
            return
        monitors = list_monitors(session.display if session.supported else None)
        if monitors:
            self._dynamic["monitors_label"].set_text("\n".join(monitors))
        else:
            self._dynamic["monitors_label"].set_text(
                "No monitor list available. Ensure xrandr is installed and an X11 display is active."
            )

    def refresh_logs(self) -> None:
        text = self.engine.tail_log(250)
        buf = self.log_view.get_buffer()
        buf.set_text(text or "No log output yet. Start the server to see messages.")
        end = buf.get_end_iter()
        self.log_view.scroll_to_iter(end, 0.0, False, 0.0, 0.0)

    def refresh_audit(self) -> None:
        text = audit.tail(self.config.dir, 250)
        buf = self.audit_view.get_buffer()
        buf.set_text(text or "No audit events yet.")
        end = buf.get_end_iter()
        self.audit_view.scroll_to_iter(end, 0.0, False, 0.0, 0.0)

    def clear_audit(self) -> None:
        audit.clear(self.config.dir)
        audit.record(self.config.dir, "audit_log_cleared")
        self.refresh_audit()
        self.show_toast("Audit log cleared")

    def copy_audit(self) -> None:
        self.copy_text(audit.tail(self.config.dir, 500) or "No audit events yet.", "audit log")

    def _on_engine_log(self, line: str) -> bool:
        if self._current_page == "logs":
            self.refresh_logs()
        return False

    def refresh_servers_and_logs(self) -> None:
        self.refresh()
        self.refresh_logs()
        self.refresh_audit()

    # ---------- button handlers ----------
    def start_server(self) -> bool:
        try:
            self.engine.start()
            self.refresh()
            cfg = self.config.tunnel_config()
            if cfg.enabled and cfg.auto_start:
                self.start_tunnel(silent=True)
            if self.config.filedrop_config()["enabled"]:
                self.start_filedrop(silent=True)
            self.show_toast("Server started")
            return True
        except (EngineError, AuthError) as exc:
            self.engine.last_error = str(exc)
            show_error_dialog(self, "Cannot start server", str(exc))
            self.refresh()
            return False

    def stop_server(self) -> bool:
        try:
            self.engine.stop()
        except Exception as exc:  # pragma: no cover - defensive
            show_error_dialog(self, "Cannot stop server", str(exc))
        if self.filedrop_proc.running:
            self.stop_filedrop(silent=True)
        self.refresh()
        self.show_toast("Server stopped")
        return False

    def toggle_server(self) -> None:
        if self.engine.is_running():
            self.stop_server()
        else:
            self.start_server()

    def copy_text(self, text: str, label: str = "value") -> None:
        copy_to_clipboard(text)
        self.show_toast(f"Copied {label}")

    def copy_primary_address(self) -> None:
        ips = self._advertised_ips()
        ip = ips[0] if ips else "127.0.0.1"
        port = int(self.config.get("port", 5900))
        self.copy_text(connection_string(ip, port), "connection address")

    def copy_clipboard_test_text(self) -> None:
        text = f"MunnaVNC clipboard test {os.getpid()}-{time.time_ns()}"
        copy_to_clipboard(text)
        self.show_toast(
            "Test text copied to the local clipboard. Paste it into your VNC client."
        )

    def copy_master_password(self) -> None:
        pw = self.config.get_master_password()
        if pw:
            self.copy_text(pw, "master password")
        elif self.config.get("master_password_in_keyring"):
            self.show_toast("Master password is locked in the OS keyring")
        else:
            self.show_toast("No master password set")

    def copy_cert_fingerprint(self) -> None:
        fingerprint = certificate_fingerprint(self.config.tls_dir / "cert.pem")
        if fingerprint:
            self.copy_text(fingerprint, "certificate fingerprint")
        else:
            self.show_toast("No certificate yet — start the server first")

    def toggle_password_visibility(self) -> None:
        self._password_visible = not self._password_visible
        self.refresh()

    def toggle_auth_password_visibility(self) -> None:
        self._auth_password_visible = not self._auth_password_visible
        self.refresh()

    def toggle_entry_visibility(self) -> None:
        self.master_entry.set_visibility(not self.master_entry.get_visibility())

    def save_master_password(self) -> None:
        password = self.master_entry.get_text()
        try:
            validate_master_password(password)
            self.config.set_master_password(password)
            audit.record(self.config.dir, "master_password_changed")
            if self.engine.is_running():
                self.engine.reload_if_running()
            self.master_entry.set_text("")
            self.refresh()
            self.show_toast("Master password saved")
        except (AuthError, EngineError) as exc:
            show_error_dialog(self, "Password update failed", str(exc))

    def change_master_password_dialog(self) -> None:
        dialog = Gtk.Dialog(title="Change master password", transient_for=self, modal=True)
        dialog.set_default_size(440, 190)
        content = dialog.get_content_area()
        content.get_style_context().add_class("dialog-body")
        content.set_spacing(12)
        content.set_border_width(18)
        content.pack_start(make_label("Change master password", "dialog-title"), False, False, 0)
        content.pack_start(
            make_label(
                "Enter a new master password (1–128 characters). 1–8 uses TigerVNC TLSVnc; "
                "9–128 uses TLSPlain with username master (bundled AppImage).",
                "dialog-text",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        entry = Gtk.Entry()
        entry.set_max_length(MAX_MASTER_PASSWORD_LEN)
        entry.set_placeholder_text("New master password (1–128 characters)")
        entry.set_visibility(False)
        content.pack_start(entry, False, False, 0)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Save", Gtk.ResponseType.OK)
        dialog.show_all()
        response = dialog.run()
        password = entry.get_text()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return
        try:
            self.config.set_master_password(password)
            audit.record(self.config.dir, "master_password_changed")
            if self.engine.is_running():
                self.engine.reload_if_running()
            self.refresh()
            self.show_toast("Master password updated — clients must reconnect")
        except (AuthError, EngineError) as exc:
            show_error_dialog(self, "Password update failed", str(exc))

    def _on_auth_switch_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        if self._updating:
            return
        enable = switch.get_active()
        if enable and detect_pam_service() is None:
            self._updating = True
            switch.set_active(False)
            self._updating = False
            show_error_dialog(
                self,
                "PAM service not available",
                "No suitable PAM service was found. Install TigerVNC's PAM service file "
                "(/etc/pam.d/tigervnc) or use master-password authentication.",
            )
            return
        self.config.set("auth_mode", "system" if enable else "master")
        audit.record(self.config.dir, "auth_mode_changed", "system" if enable else "master")
        try:
            if self.engine.is_running():
                self.engine.reload_if_running()
            self.refresh()
            self.show_toast("Authentication mode updated")
        except EngineError as exc:
            show_error_dialog(self, "Authentication change failed", str(exc))
            self.refresh()

    def _on_listen_scope_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        if self._updating:
            return
        mode = "lan" if switch.get_active() else "localhost"
        old_mode = str(self.config.get("listen_mode", "lan") or "lan")
        if old_mode == mode:
            return
        self.config.set("listen_mode", mode)
        audit.record(self.config.dir, "listen_mode_changed", f"{old_mode} -> {mode}")
        try:
            if self.engine.is_running():
                self.engine.reload_if_running()
            self._sync_tunnel_after_vnc_change()
            self._addr_sig = None
            self.refresh()
            self.refresh_firewall()
            self.show_toast("LAN access enabled" if mode == "lan" else "Localhost-only mode enabled")
        except EngineError as exc:
            show_error_dialog(self, "Access scope change failed", str(exc))
            self.refresh()

    def apply_port(self) -> None:
        port = int(self.port_spin.get_value())
        old_port = self.config.get("port")
        if old_port == port:
            self.show_toast("Port unchanged")
            return
        self.config.set("port", port)
        audit.record(self.config.dir, "port_changed", f"{old_port} -> {port}")
        try:
            if self.engine.is_running():
                self.engine.reload_if_running()
            self._sync_tunnel_after_vnc_change()
            self.refresh()
            self.refresh_firewall()
            self.show_toast(f"Port set to {port}")
        except EngineError as exc:
            show_error_dialog(self, "Port change failed", str(exc))
            self.refresh()

    def _on_autostart_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        if self._updating:
            return
        enabled = switch.get_active()
        try:
            set_autostart(enabled)
            self.config.set("autostart", enabled)
            self.show_toast("Autostart enabled" if enabled else "Autostart disabled")
        except OSError as exc:
            show_error_dialog(self, "Autostart failed", str(exc))

    def _on_start_on_launch_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        self.config.set("start_on_launch", switch.get_active())

    def open_config_folder(self) -> None:
        try:
            subprocess.Popen(
                ["xdg-open", str(self.config.dir)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=clean_subprocess_env(),
            )
        except OSError:
            show_message_dialog(self, "Config folder", str(self.config.dir))

    def reset_settings_dialog(self) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK_CANCEL,
            text="Reset all FreeVNC Server settings?",
        )
        dialog.format_secondary_text(
            "This stops the server if running, resets port/auth/settings to defaults, and generates "
            "a new master password."
        )
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return
        try:
            if self.engine.is_running():
                self.engine.stop()
            self.config.reset()
            audit.record(self.config.dir, "settings_reset")
            self._addr_sig = None
            self.refresh()
            self.refresh_firewall()
            self.refresh_audit()
            self.show_toast("Settings reset")
        except (AuthError, OSError) as exc:
            show_error_dialog(self, "Reset failed", str(exc))

    def clear_logs(self) -> None:
        if self.engine.is_running():
            show_message_dialog(self, "Server is running", "Stop the server before clearing the log.")
            return
        self.engine.clear_log()
        self.refresh_logs()
        self.show_toast("Log cleared")

    def copy_log(self) -> None:
        self.copy_text(self.engine.tail_log(500), "log")

    def show_licenses_dialog(self) -> None:
        dialog = Gtk.Dialog(title="Licenses & Notices", transient_for=self, modal=True)
        dialog.set_default_size(620, 460)
        content = dialog.get_content_area()
        content.get_style_context().add_class("dialog-body")
        content.set_spacing(10)
        content.set_border_width(18)
        content.pack_start(make_label("Licenses & Notices", "dialog-title"), False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.override_font(Pango.FontDescription("monospace 10"))
        view.get_buffer().set_text(
            f"FreeVNC Server prototype v{__version__}\n"
            "Independent clean-room UI; does not include RealVNC code, assets, or services.\n\n"
            "Bundled engine: TigerVNC 1.16.2 (x0vncserver, w0vncserver, vncpasswd)\n"
            "TigerVNC is free/open-source software distributed under the GNU General Public License. "
            "When redistributing an AppImage that bundles TigerVNC binaries, include the TigerVNC "
            "license text and comply with source-offer obligations. Check the exact TigerVNC version "
            "and /usr/share/doc/tigervnc-scraping-server/copyright in the build environment.\n\n"
            "OpenSSL: Apache-style OpenSSL license.\n"
            "Python: PSF License.\n"
            "GTK / PyGObject: LGPL/GPL-compatible licenses.\n"
            "PyInstaller: GPL with bootloader exception.\n"
            "rathole v0.5.0 (tunnel transport): Apache-2.0, "
            "https://github.com/rathole-org/rathole — full license text and source offer "
            "are shipped in the AppImage under usr/share/freevnc/licenses/.\n\n"
            "This prototype is provided as-is without warranty. Use on trusted networks and review "
            "docs/SECURITY.md before exposing it to untrusted networks."
        )
        scroll.add(view)
        content.pack_start(scroll, True, True, 0)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    # ---------- coming soon / helpers ----------
    def open_coming_soon(self, feature_id: str) -> None:
        feature = get_feature(feature_id)
        if feature is None:
            self.open_coming_soon_feature("Coming Soon", "This feature is planned for a future build.")
            return
        show_coming_soon(self, feature.title, feature.description)

    def open_coming_soon_feature(self, title: str, detail: str | None = None) -> None:
        show_coming_soon(self, title, detail)

    def show_toast(self, message: str) -> None:
        self.toast_label.set_text(message)
        if self._toast_timer is not None:
            try:
                GLib.source_remove(self._toast_timer)
            except Exception:
                pass
        self._toast_timer = GLib.timeout_add(2200, self._clear_toast)

    def _clear_toast(self) -> bool:
        self._toast_timer = None
        self.toast_label.set_text("")
        return False

    # Test/debug helper: trigger any Coming Soon button programmatically
    def trigger_coming_soon(self, feature_id: str, *, auto_close_ms: int = 120) -> None:
        feature = get_feature(feature_id)
        if feature:
            show_coming_soon(self, feature.title, feature.description, auto_close_ms=auto_close_ms)
