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

    def test_all_pages_build_and_switch(self):
        from app.ui.app_window import PAGE_DEFS

        for key, _title, _icon in PAGE_DEFS:
            self.window.show_page(key)
            self._pump()
            self.assertEqual(self.window.stack.get_visible_child_name(), key)
            self.assertTrue(self.window.page_title_label.get_text())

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
        from app.engine import detect_session

        self.window.show_page("sessions")
        self._pump()
        status = self.window._dynamic.get("clipboard_status_label")
        self.assertIsNotNone(status)
        button = self.window._dynamic.get("clipboard_test_button")
        session = detect_session()
        if session.session_type == "x11" and session.supported:
            self.assertIn("Active", status.get_text())
            self.assertIsNotNone(button)
            button.clicked()
            self._pump()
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
        else:
            self.assertIn("Not available", status.get_text())
            self.assertIsNone(button)

    def test_clipboard_card_wayland_unavailable(self):
        from app.engine import SessionInfo

        fake_session = SessionInfo("wayland", "wayland-0", True, "Wayland session detected.")
        with unittest.mock.patch(
            "app.ui.app_window.detect_session", return_value=fake_session
        ):
            card = self.window._build_clipboard_card()
            self.assertIsNotNone(card)
            status = self.window._dynamic["clipboard_status_label"]
            self.assertIn("Not available", status.get_text())
            self.assertIsNone(self.window._dynamic["clipboard_test_button"])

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


if __name__ == "__main__":
    unittest.main()
