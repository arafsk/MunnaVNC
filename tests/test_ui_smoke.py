"""GTK UI smoke tests. Run under a display or xvfb-run on Linux."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import gi

    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gtk

    GTK_AVAILABLE = True
except Exception:  # pragma: no cover
    GTK_AVAILABLE = False


class FakeEngine:
    def __init__(self, config):
        self.config = config
        self._running = False
        self.log_file = config.log_file
        self.last_error = None
        self._on_log = None
        self.started = 0
        self.stopped = 0

    def is_running(self):
        return self._running

    def start(self):
        self.started += 1
        self._running = True
        return int(self.config.get("port", 5900))

    def stop(self):
        self.stopped += 1
        self._running = False

    def reload_if_running(self):
        if self._running:
            self.stop()
            self.start()

    def client_count(self):
        return 1 if self._running else 0

    def tail_log(self, lines=200):
        return "fake log line\n" * 2

    def clear_log(self):
        pass

    def diagnostics(self):
        return {
            "running": self._running,
            "pid": 123 if self._running else None,
            "port": int(self.config.get("port", 5900)),
            "auth_mode": self.config.get("auth_mode", "master"),
            "listen_mode": self.config.get("listen_mode", "lan"),
            "x0vncserver": "/usr/bin/x0vncserver",
            "w0vncserver": "/usr/bin/w0vncserver",
            "vncpasswd": "/usr/bin/vncpasswd",
            "openssl": "/usr/bin/openssl",
            "pam_service": "tigervnc",
            "openssl_missing": False,
        }


@unittest.skipUnless(GTK_AVAILABLE, "GTK/PyGObject not available")
class TestUiSmoke(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        fake = self.bin_dir / "vncpasswd"
        fake.write_text("#!/bin/sh\nprintf '12345678'\n")
        fake.chmod(0o755)
        self._old_env = {}
        for key, val in {
            "FREEVNC_CONFIG_DIR": str(self.tmp / "cfg"),
            "FREEVNC_BIN_DIR": str(self.bin_dir),
            "XDG_CONFIG_HOME": str(self.tmp / "xdg"),
            "HOME": str(self.tmp),
            "DBUS_SESSION_BUS_ADDRESS": None,
            "FREEVNC_BUNDLED": None,
        }.items():
            self._old_env[key] = os.environ.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

        from app.config import ConfigStore
        from app.ui.app_window import MainWindow

        self.config = ConfigStore(Path(self.tmp / "cfg"))
        self.engine = FakeEngine(self.config)
        self.window = MainWindow(self.config, self.engine, auto_refresh=False)
        self.window.show_all()
        self.window.refresh()

    def tearDown(self):
        try:
            self.window.destroy()
        except Exception:
            pass
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self._tmp.cleanup()

    def _pump(self):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def _window_with_session(self, session):
        from app.ui.app_window import MainWindow

        with unittest.mock.patch(
            "app.ui.app_window.detect_session", return_value=session
        ):
            window = MainWindow(self.config, self.engine, auto_refresh=False)
            window.show_all()
            self._pump()
        return window

    def _build_clipboard_card_for(self, session):
        with unittest.mock.patch(
            "app.ui.app_window.detect_session", return_value=session
        ):
            return self.window._build_clipboard_card()

    def test_all_pages_build_and_switch(self):
        from app.ui.app_window import PAGE_DEFS

        for key, _title, _icon in PAGE_DEFS:
            self.window.show_page(key)
            self._pump()
            self.assertEqual(self.window.stack.get_visible_child_name(), key)
            self.assertTrue(self.window.page_title_label.get_text())
            if key == "sessions":
                self.assertIsNotNone(
                    self.window._dynamic.get("clipboard_status_label")
                )

    def test_start_stop_buttons_call_engine(self):
        self.window.start_server()
        self._pump()
        self.assertTrue(self.engine.is_running())
        self.assertEqual(self.engine.started, 1)
        self.window.stop_server()
        self._pump()
        self.assertFalse(self.engine.is_running())
        self.assertEqual(self.engine.stopped, 1)

    def test_coming_soon_dialog_opens_and_closes(self):
        self.window.trigger_coming_soon("file_transfer", auto_close_ms=80)
        self._pump()
        # If dialog.run returned, the flow completed without exception.

    def test_clipboard_card_and_copy_test(self):
        from app.engine import SessionInfo

        fake_session = SessionInfo("x11", ":99", True, "X11 display :99 detected.")
        window = self._window_with_session(fake_session)
        try:
            window.show_page("sessions")
            self._pump()
            badge = window._dynamic["clipboard_badge_label"]
            self.assertIn("Active (X11)", badge.get_text())
            button = window._dynamic["clipboard_test_button"]
            self.assertIsNotNone(button)

            button.clicked()
            self._pump()
            toast = window.toast_label.get_text()
            self.assertIn("local clipboard", toast)
            self.assertNotIn("remote", toast.lower())

            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            deadline = time.time() + 3
            text = None
            while time.time() < deadline:
                self._pump()
                text = clipboard.wait_for_text()
                if text:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(text)
            if text is None:
                self.fail("clipboard did not return text")
            self.assertTrue(text.startswith("MunnaVNC clipboard test"))
        finally:
            window.destroy()

    def test_clipboard_card_wayland_unavailable(self):
        from app.engine import SessionInfo

        fake_session = SessionInfo("wayland", "wayland-0", True, "Wayland session detected.")
        self._build_clipboard_card_for(fake_session)
        badge = self.window._dynamic["clipboard_badge_label"]
        self.assertIn("Unavailable (Wayland)", badge.get_text())
        status = self.window._dynamic["clipboard_status_label"]
        self.assertIn("no clipboard support", status.get_text())
        self.assertIsNone(self.window._dynamic["clipboard_test_button"])

    def test_clipboard_card_no_x11_session(self):
        from app.engine import SessionInfo

        fake_session = SessionInfo(
            "none",
            "",
            False,
            "No X11 display found. Start FreeVNC inside a graphical X11 session.",
        )
        self._build_clipboard_card_for(fake_session)
        badge = self.window._dynamic["clipboard_badge_label"]
        self.assertIn("Unavailable (no X11)", badge.get_text())
        status = self.window._dynamic["clipboard_status_label"]
        self.assertIn("No X11 display found", status.get_text())
        self.assertIsNone(self.window._dynamic["clipboard_test_button"])

    def test_clipboard_card_wayland_unsupported(self):
        from app.engine import SessionInfo

        fake_session = SessionInfo(
            "wayland",
            "wayland-0",
            False,
            "Wayland session detected, but w0vncserver is not available.",
        )
        self._build_clipboard_card_for(fake_session)
        badge = self.window._dynamic["clipboard_badge_label"]
        self.assertIn("Unavailable (Wayland)", badge.get_text())
        status = self.window._dynamic["clipboard_status_label"]
        self.assertIn("w0vncserver is not available", status.get_text())
        self.assertIsNone(self.window._dynamic["clipboard_test_button"])

    def test_dashboard_clipboard_badge_states(self):
        from app.engine import SessionInfo

        cases = [
            (SessionInfo("x11", ":99", True, "X11 display :99 detected."), "Active (X11)"),
            (
                SessionInfo("wayland", "wayland-0", True, "Wayland session detected."),
                "Unavailable (Wayland)",
            ),
            (
                SessionInfo(
                    "wayland",
                    "wayland-0",
                    False,
                    "Wayland session detected, but w0vncserver is not available.",
                ),
                "Unavailable (Wayland)",
            ),
            (
                SessionInfo(
                    "none",
                    "",
                    False,
                    "No X11 display found. Start FreeVNC inside a graphical X11 session.",
                ),
                "Unavailable (no X11)",
            ),
        ]
        for session, expected in cases:
            window = self._window_with_session(session)
            try:
                badge = window._dynamic.get("dash_clipboard_badge")
                self.assertIsNotNone(badge)
                self.assertIn(expected, badge.get_text())
            finally:
                window.destroy()

    def test_auth_toggle_switches_config(self):
        with unittest.mock.patch("app.ui.app_window.detect_pam_service", return_value="tigervnc"):
            self.window.auth_switch.set_active(True)
            self._pump()
            self.assertEqual(self.config.get("auth_mode"), "system")
            self.window.auth_switch.set_active(False)
            self._pump()
            self.assertEqual(self.config.get("auth_mode"), "master")

    def test_save_master_password(self):
        self.window.master_entry.set_text("abcd1234")
        self.window.save_master_password()
        self._pump()
        self.assertEqual(self.config.get_master_password(), "abcd1234")

    def test_long_password_and_fingerprint_ui(self):
        import base64
        import hashlib

        from app.auth import MAX_MASTER_PASSWORD_LEN

        self.assertEqual(
            self.window.master_entry.get_max_length(), MAX_MASTER_PASSWORD_LEN
        )
        der = b"ui-fingerprint-test"
        self.config.tls_dir.mkdir(parents=True, exist_ok=True)
        (self.config.tls_dir / "cert.pem").write_text(
            "-----BEGIN CERTIFICATE-----\n"
            + base64.b64encode(der).decode()
            + "\n-----END CERTIFICATE-----\n"
        )
        with unittest.mock.patch.dict(os.environ, {"FREEVNC_BUNDLED": "1"}):
            self.config.set_master_password("LongMasterPass123")
        self.window.refresh()
        self._pump()
        self.assertEqual(self.config.master_auth_scheme(), "hash")
        self.assertIn(
            "TLSPlain",
            self.window._dynamic["conn_auth_detail_label"].get_text(),
        )
        self.assertIn(
            "username master",
            self.window._dynamic["conn_summary_label"].get_text(),
        )
        digest = hashlib.sha256(der).hexdigest().upper()
        expected = ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))
        self.assertIn(
            expected, self.window._dynamic["cert_fingerprint_label"].get_text()
        )
        self.assertEqual(
            self.window._dynamic["dash_password"].get_text(), "••••••••"
        )
        self.window.toggle_password_visibility()
        self.assertEqual(
            self.window._dynamic["dash_password"].get_text(), "LongMasterPass123"
        )

    def test_listen_switch_switches_config(self):
        with unittest.mock.patch(
            "app.ui.app_window.detect_firewall",
            return_value=unittest.mock.Mock(summary="Firewall check stubbed", command=None),
        ):
            self.window.listen_switch.set_active(False)
            self._pump()
            self.assertEqual(self.config.get("listen_mode"), "localhost")
            self.window.listen_switch.set_active(True)
            self._pump()
            self.assertEqual(self.config.get("listen_mode"), "lan")
        from app import audit

        text = audit.tail(self.config.dir)
        self.assertIn("listen_mode_changed", text)


class FakeTunnel:
    """Stand-in for TunnelProcess in UI tests."""

    def __init__(self, fail_with: str | None = None):
        self.running = False
        self.last_error = None
        self.started = 0
        self.stopped = 0
        self._fail_with = fail_with

    def is_running(self) -> bool:
        return self.running

    def stop(self) -> None:
        self.stopped += 1
        self.running = False

    def start(self, cfg, client_path) -> int:
        self.started += 1
        if self._fail_with:
            self.last_error = self._fail_with
            raise RuntimeError(self._fail_with)
        self.running = True
        return 1234

    def tail_log(self, lines: int = 200) -> str:
        return ""


def _collect_texts(widget) -> list[str]:
    texts: list[str] = []
    if widget is None:
        return texts
    if isinstance(widget, Gtk.Label):
        texts.append(widget.get_text())
    if isinstance(widget, Gtk.TextView):
        buffer = widget.get_buffer()
        texts.append(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False))
    try:
        children = widget.get_children()
    except Exception:
        children = []
    for child in children:
        texts.extend(_collect_texts(child))
    return texts


def _find_buttons(widget, label: str) -> list:
    found = []
    if widget is None:
        return found
    if isinstance(widget, Gtk.Button) and widget.get_label() == label:
        found.append(widget)
    try:
        children = widget.get_children()
    except Exception:
        children = []
    for child in children:
        found.extend(_find_buttons(child, label))
    return found


@unittest.skipUnless(GTK_AVAILABLE, "GTK/PyGObject not available")
class TestTunnelUi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        fake = self.bin_dir / "vncpasswd"
        fake.write_text("#!/bin/sh\nprintf '12345678'\n")
        fake.chmod(0o755)
        self._old_env = {}
        for key, val in {
            "FREEVNC_CONFIG_DIR": str(self.tmp / "cfg"),
            "FREEVNC_BIN_DIR": str(self.bin_dir),
            "XDG_CONFIG_HOME": str(self.tmp / "xdg"),
            "HOME": str(self.tmp),
            "DBUS_SESSION_BUS_ADDRESS": None,
            "FREEVNC_BUNDLED": None,
        }.items():
            self._old_env[key] = os.environ.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        from app.config import ConfigStore
        from app.ui.app_window import MainWindow

        self.config = ConfigStore(Path(self.tmp / "cfg"))
        self.engine = FakeEngine(self.config)
        self.window = MainWindow(self.config, self.engine, auto_refresh=False)
        self.window.show_all()
        self.window.refresh()
        self._pump()

    def tearDown(self):
        try:
            self.window.destroy()
        except Exception:
            pass
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self._tmp.cleanup()

    def _pump(self):
        from gi.repository import Gtk

        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def _save_tunnel_config(self, **overrides):
        from app import tunnel

        cfg = tunnel.TunnelConfig(
            enabled=True,
            server_host="relay.example.com",
            server_port=2333,
            public_port=5901,
            transport="tcp",
            token="tok-test",
            server_private_key="priv-b64",
            server_public_key="pub-b64",
            vnc_port=5900,
        )
        for key, value in overrides.items():
            setattr(cfg, key, value)
        self.config.save_tunnel_config(cfg)
        return cfg

    def _install_fake_tunnel(self, fail_with: str | None = None) -> FakeTunnel:
        fake = FakeTunnel(fail_with=fail_with)
        self.window.tunnel_proc = fake  # type: ignore[assignment]
        return fake

    def test_remote_access_card_renders_on_connection_page(self):
        self.window.show_page("connection")
        self._pump()
        badge = self.window._dynamic["tun_status_badge"]
        self.assertIn("Disabled", badge.get_text())
        self.assertEqual(self.window._dynamic["tun_endpoint_label"].get_text(), "—")
        self.assertIn("Tunnel disabled", self.window._dynamic["tun_status_label"].get_text())
        self.assertIsNotNone(self.window._dynamic["tun_host_entry"])
        self.assertIsNotNone(self.window._dynamic["tun_export_btn"])

    def test_tunnel_start_updates_status(self):
        self._save_tunnel_config()
        fake = self._install_fake_tunnel()
        self.window.show_page("connection")
        self._pump()
        self.assertTrue(self.window.start_tunnel())
        self._pump()
        self.assertEqual(fake.started, 1)
        self.assertIn("Connected", self.window._dynamic["tun_status_badge"].get_text())
        self.assertEqual(
            self.window._dynamic["tun_endpoint_label"].get_text(),
            "relay.example.com:5901",
        )
        self.assertIn("Connected", self.window._dynamic["tun_status_label"].get_text())

    def test_tunnel_error_shows_last_error(self):
        self._save_tunnel_config()
        self._install_fake_tunnel(fail_with="boom")
        self.window.show_page("connection")
        self._pump()
        from unittest import mock

        with mock.patch("app.ui.app_window.show_error_dialog"):
            self.assertFalse(self.window.start_tunnel())
        self._pump()
        self.assertIn("Error", self.window._dynamic["tun_status_badge"].get_text())
        self.assertIn("boom", self.window._dynamic["tun_status_label"].get_text())

    def test_export_dialog_contains_server_private_key_and_unit(self):
        self._save_tunnel_config(transport="noise")
        dialog = self.window._build_vps_export_dialog()
        try:
            texts = "\n".join(_collect_texts(dialog))
            self.assertIn("local_private_key", texts)
            self.assertIn("priv-b64", texts)
            self.assertIn("ExecStart", texts)
            self.assertIn("rathole server", texts)
            unit_texts = [t for t in texts.splitlines() if "ExecStart" in t]
            # The systemd unit must not carry the token (it lives in server.toml only).
            self.assertTrue(unit_texts)
            self.assertNotIn("tok-test", "\n".join(unit_texts))
        finally:
            dialog.destroy()

    def test_network_page_has_live_tunnel_summary(self):
        self.window.show_page("network")
        self._pump()
        badge = self.window._dynamic["tun_net_badge"]
        self.assertIn("Disabled", badge.get_text())
        buttons = _find_buttons(self.window, "Open Remote access")
        self.assertTrue(buttons, "expected an Open Remote access button on the Network page")

    def test_dashboard_open_remote_access_navigates(self):
        self.window.show_page("dashboard")
        self._pump()
        button = self.window._dynamic["dash_open_remote_btn"]
        button.clicked()
        self._pump()
        self.assertEqual(self.window.stack.get_visible_child_name(), "connection")


class FakeFileDrop:
    """Stand-in for FileDropController in UI tests."""

    def __init__(self, fail_with=None, received=None):
        self.running = False
        self.last_error = None
        self.started = 0
        self.stopped = 0
        self.received = list(received or [])
        self.last_cfg = None
        self._fail_with = fail_with

    def start(self, cfg):
        self.started += 1
        self.last_cfg = cfg
        if self._fail_with:
            self.last_error = self._fail_with
            return False
        self.running = True
        self.last_error = None
        return True

    def stop(self):
        self.stopped += 1
        self.running = False

    @property
    def port(self):
        return int(self.last_cfg["port"]) if self.last_cfg else 0


@unittest.skipUnless(GTK_AVAILABLE, "GTK/PyGObject not available")
class TestFileDropUi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        fake = self.bin_dir / "vncpasswd"
        fake.write_text("#!/bin/sh\nprintf '12345678'")
        fake.chmod(0o755)
        self._old_env = {}
        for key, val in {
            "FREEVNC_CONFIG_DIR": str(self.tmp / "cfg"),
            "FREEVNC_BIN_DIR": str(self.bin_dir),
            "XDG_CONFIG_HOME": str(self.tmp / "xdg"),
            "HOME": str(self.tmp),
            "DBUS_SESSION_BUS_ADDRESS": None,
            "FREEVNC_BUNDLED": None,
        }.items():
            self._old_env[key] = os.environ.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        from app.config import ConfigStore
        from app.ui.app_window import MainWindow

        self.config = ConfigStore(Path(self.tmp / "cfg"))
        self.engine = FakeEngine(self.config)
        self.window = MainWindow(self.config, self.engine, auto_refresh=False)
        self.window.show_all()
        self.window.refresh()
        self._pump()

    def tearDown(self):
        try:
            self.window.destroy()
        except Exception:
            pass
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self._tmp.cleanup()

    def _pump(self):
        from gi.repository import Gtk

        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def _save_filedrop_config(self, **overrides):
        cfg = {
            "enabled": True,
            "port": 5902,
            "target_dir": str(self.tmp / "inbox"),
            "policy": "auto",
            "token": "fd-token-123",
        }
        cfg.update(overrides)
        self.config.save_filedrop(cfg)
        return cfg

    def _install_fake_filedrop(self, fail_with=None, received=None):
        fake = FakeFileDrop(fail_with=fail_with, received=received or [])
        self.window.filedrop_proc = fake  # type: ignore[assignment]
        return fake

    def _open_connection(self):
        self.window.show_page("connection")
        self._pump()

    def test_filedrop_card_shows_endpoint_token_folder_and_notice(self):
        self._save_filedrop_config()
        self._open_connection()
        texts = "\n".join(_collect_texts(self.window.stack.get_visible_child()))
        self.assertIn("https://127.0.0.1:5902/", texts)
        self.assertIn("fd-token-123", texts)
        self.assertEqual(
            self.window.fd_target_entry.get_text(),
            str(self.tmp / "inbox"),
        )
        self.assertIn("draft-compatible viewer", texts)
        self.assertIn("do not support it", texts)

    def test_filedrop_start_stop_updates_status(self):
        self._save_filedrop_config()
        fake = self._install_fake_filedrop()
        self._open_connection()
        self.window._dynamic["fd_start_btn"].clicked()
        self._pump()
        self.assertEqual(fake.started, 1)
        self.assertTrue(fake.running)
        self.assertIn("Running", self.window._dynamic["fd_status_badge"].get_text())
        self.assertIn("Listening on", self.window._dynamic["fd_status_label"].get_text())
        self.window._dynamic["fd_stop_btn"].clicked()
        self._pump()
        self.assertEqual(fake.stopped, 1)
        self.assertFalse(fake.running)
        self.assertIn("Stopped", self.window._dynamic["fd_status_badge"].get_text())

    def test_filedrop_received_files_listed(self):
        self._save_filedrop_config()
        self._install_fake_filedrop(
            received=[
                {
                    "name": "report.txt",
                    "size": 5,
                    "sha256": "a" * 64,
                    "path": str(self.tmp / "inbox" / "report.txt"),
                }
            ]
        )
        self._open_connection()
        texts = "\n".join(_collect_texts(self.window))
        self.assertIn("report.txt", texts)
        self.assertIn("5 bytes", texts)

    def test_filedrop_start_error_shows_last_error(self):
        self._save_filedrop_config()
        self._install_fake_filedrop(fail_with="port already in use")
        self._open_connection()
        from unittest import mock

        with mock.patch("app.ui.app_window.show_error_dialog"):
            self.assertFalse(self.window.start_filedrop())
        self._pump()
        self.assertIn("Error", self.window._dynamic["fd_status_badge"].get_text())
        self.assertIn(
            "port already in use", self.window._dynamic["fd_status_label"].get_text()
        )

    def test_start_server_auto_starts_and_stops_filedrop(self):
        self._save_filedrop_config()
        fake = self._install_fake_filedrop()
        self.assertTrue(self.window.start_server())
        self._pump()
        self.assertEqual(fake.started, 1)
        self.assertTrue(fake.running)
        self.window.stop_server()
        self._pump()
        self.assertEqual(fake.stopped, 1)
        self.assertFalse(fake.running)

    def test_start_server_skips_filedrop_when_disabled(self):
        self._save_filedrop_config(enabled=False)
        fake = self._install_fake_filedrop()
        self.assertTrue(self.window.start_server())
        self._pump()
        self.assertEqual(fake.started, 0)

    def test_filedrop_toggle_persists_enabled_and_token(self):
        self._save_filedrop_config(enabled=False, token="")
        self._open_connection()
        self.window._dynamic["fd_toggle"].set_active(True)
        self._pump()
        cfg = self.config.filedrop_config()
        self.assertTrue(cfg["enabled"])
        self.assertTrue(cfg["token"])
        self.window._dynamic["fd_toggle"].set_active(False)
        self._pump()
        self.assertFalse(self.config.filedrop_config()["enabled"])


if __name__ == "__main__":
    unittest.main()
