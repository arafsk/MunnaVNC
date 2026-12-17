"""Unit tests for FreeVNC Server core modules (no GUI/display required)."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import auth, config, engine, features, network, paths  # noqa: E402


class FakeVncPasswdMixin:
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
        }.items():
            self._old_env[key] = os.environ.get(key)
            os.environ[key] = val

    def tearDown(self):
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self._tmp.cleanup()


class TestAuth(FakeVncPasswdMixin, unittest.TestCase):
    def test_validate_password_rules(self):
        auth.validate_master_password("abc123")
        with self.assertRaises(auth.AuthError):
            auth.validate_master_password("")
        with self.assertRaises(auth.AuthError):
            auth.validate_master_password("123456789")
        with self.assertRaises(auth.AuthError):
            auth.validate_master_password("bad\npass")
        with self.assertRaises(auth.AuthError):
            auth.validate_master_password("bad\x00pass")

    def test_generate_password(self):
        samples = [auth.generate_password() for _ in range(25)]
        for pw in samples:
            self.assertEqual(len(pw), 8)
            self.assertTrue(all(c in auth.PASSWORD_ALPHABET for c in pw))
        self.assertGreater(len(set(samples)), 1)

    def test_write_vnc_password_uses_binary_and_0600(self):
        out = self.tmp / "passwd"
        auth.write_vnc_password("secret", out)
        self.assertEqual(out.read_bytes(), b"12345678")
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        self.assertTrue(auth.vnc_password_file_valid(out))

    def test_detect_pam_service(self):
        with mock.patch.object(auth.Path, "is_file", return_value=True):
            self.assertIn(auth.detect_pam_service(), auth.PAM_SERVICE_CANDIDATES)
        with mock.patch.object(auth.Path, "is_file", return_value=False):
            self.assertIsNone(auth.detect_pam_service())

    def test_current_username(self):
        user = auth.current_username()
        self.assertTrue(isinstance(user, str) and len(user) > 0)


class TestConfig(FakeVncPasswdMixin, unittest.TestCase):
    def test_defaults_and_persistence(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        self.assertEqual(store.get("port"), 5900)
        self.assertEqual(store.get("auth_mode"), "master")
        store.set("port", 5905)
        again = config.ConfigStore(Path(self.tmp / "cfg"))
        self.assertEqual(again.get("port"), 5905)
        self.assertEqual(stat.S_IMODE(store.path.stat().st_mode), 0o600)

    def test_ensure_master_password_generates_and_writes_file(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        pw = store.ensure_master_password()
        self.assertEqual(len(pw), 8)
        self.assertEqual(store.password_file.read_bytes(), b"12345678")
        self.assertEqual(store.get("master_password"), pw)

    def test_set_master_password_validation(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        store.set_master_password("abcd")
        self.assertEqual(store.get("master_password"), "abcd")
        with self.assertRaises(auth.AuthError):
            store.set_master_password("toolongpassword")
        self.assertEqual(store.get("master_password"), "abcd")

    def test_effective_desktop_name(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        self.assertTrue(store.effective_desktop_name().endswith("(FreeVNC)"))
        store.set("desktop_name", "Lab Server")
        self.assertEqual(store.effective_desktop_name(), "Lab Server")

    def test_autostart_toggle(self):
        path = config.set_autostart(True)
        self.assertIsNotNone(path)
        self.assertTrue(path.is_file())
        content = path.read_text()
        self.assertIn("FreeVNC Server", content)
        self.assertTrue(config.autostart_enabled())
        config.set_autostart(False)
        self.assertFalse(path.exists())
        self.assertFalse(config.autostart_enabled())


class TestFeatures(unittest.TestCase):
    def test_feature_registry(self):
        self.assertTrue(features.FEATURES)
        self.assertIsNotNone(features.get_feature("direct_lan"))
        self.assertIsNone(features.get_feature("does_not_exist"))
        self.assertIn("file_transfer", features.coming_soon_ids())
        self.assertNotIn("wayland", features.coming_soon_ids())
        self.assertEqual(features.get_feature("wayland").status, "active")
        for feature in features.FEATURES:
            self.assertIn(feature.status, ("active", "coming_soon"))
        self.assertTrue(features.features_by_category("network"))


class TestNetwork(unittest.TestCase):
    def test_connection_string_and_ports(self):
        self.assertEqual(network.connection_string("192.168.1.5", 5900), "192.168.1.5:5900")
        port = network.find_free_port(45000, 45100)
        self.assertTrue(45000 <= port <= 45100)
        self.assertTrue(network.port_available(port))
        self.assertFalse(network.port_available(70000))

    def test_client_count_and_addresses(self):
        self.assertGreaterEqual(network.count_established_clients(5900), 0)
        for ip in network.list_local_ipv4():
            self.assertNotIn(" ", ip)
        self.assertTrue(isinstance(network.primary_address(), str))

    def test_list_monitors_returns_list(self):
        monitors = network.list_monitors()
        self.assertIsInstance(monitors, list)


class FakeSession:
    def __init__(self, supported=True, session_type="x11", display=":99"):
        self.supported = supported
        self.session_type = session_type
        self.display = display
        self.message = "ok" if supported else "unsupported"


class TestEngine(FakeVncPasswdMixin, unittest.TestCase):
    def _make_store(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        store.set_master_password("abcd")
        store.tls_dir.mkdir(parents=True, exist_ok=True)
        (store.tls_dir / "key.pem").write_text("key")
        (store.tls_dir / "cert.pem").write_text("cert")
        return store

    def test_detect_session_x11(self):
        env = {"DISPLAY": ":99", "XDG_SESSION_TYPE": "x11"}
        with mock.patch.dict(os.environ, env, clear=True):
            info = engine.detect_session()
            self.assertEqual(info.session_type, "x11")
            self.assertTrue(info.supported)

    def test_detect_session_wayland_supported(self):
        env = {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(engine, "find_binary", return_value="/usr/bin/w0vncserver"):
            info = engine.detect_session()
            self.assertEqual(info.session_type, "wayland")
            self.assertTrue(info.supported)
            self.assertEqual(info.display, "wayland-0")

    def test_detect_session_wayland_missing_backend(self):
        env = {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(engine, "find_binary", return_value=None):
            info = engine.detect_session()
            self.assertEqual(info.session_type, "wayland")
            self.assertFalse(info.supported)
            self.assertIn("w0vncserver", info.message)

    def test_detect_session_force_x11_overrides_wayland(self):
        env = {
            "DISPLAY": ":99",
            "XDG_SESSION_TYPE": "wayland",
            "WAYLAND_DISPLAY": "wayland-0",
            "FREEVNC_FORCE_X11": "1",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            info = engine.detect_session()
            self.assertEqual(info.session_type, "x11")
            self.assertTrue(info.supported)
            self.assertEqual(info.display, ":99")

    def test_detect_session_none(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(engine.Path, "is_dir", return_value=False):
                info = engine.detect_session()
                self.assertEqual(info.session_type, "none")
                self.assertFalse(info.supported)

    def test_build_command_master(self):
        store = self._make_store()
        eng = engine.ServerEngine(store)
        session = FakeSession()
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"):
            cmd = eng.build_command(session)
        self.assertEqual(cmd[0], "/usr/bin/x0vncserver")
        self.assertIn("-SecurityTypes", cmd)
        self.assertEqual(cmd[cmd.index("-SecurityTypes") + 1], "TLSVnc")
        self.assertEqual(cmd[cmd.index("-PasswordFile") + 1], str(store.password_file))
        self.assertIn("-X509Key", cmd)
        self.assertIn("-X509Cert", cmd)
        self.assertIn("-rfbport", cmd)

    def test_build_command_system_auth(self):
        store = self._make_store()
        store.set("auth_mode", "system")
        eng = engine.ServerEngine(store)
        session = FakeSession()
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch.object(engine, "detect_pam_service", return_value="tigervnc"), \
                mock.patch.object(engine, "current_username", return_value="tester"):
            cmd = eng.build_command(session)
        self.assertEqual(cmd[cmd.index("-SecurityTypes") + 1], "TLSPlain,TLSVnc")
        self.assertEqual(cmd[cmd.index("-PAMService") + 1], "tigervnc")
        self.assertEqual(cmd[cmd.index("-PlainUsers") + 1], "tester")

    def test_build_command_wayland_master(self):
        store = self._make_store()
        eng = engine.ServerEngine(store)
        session = FakeSession(session_type="wayland", display="wayland-0")
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"):
            cmd = eng.build_command(session)
        self.assertEqual(cmd[0], "/usr/bin/w0vncserver")
        for flag in ("-display", "-fg", "-verbose"):
            self.assertNotIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("-SecurityTypes") + 1], "TLSVnc")
        self.assertEqual(cmd[cmd.index("-PasswordFile") + 1], str(store.password_file))
        self.assertIn("-X509Key", cmd)
        self.assertIn("-X509Cert", cmd)
        self.assertIn("-rfbport", cmd)

    def test_build_command_wayland_system_auth(self):
        store = self._make_store()
        store.set("auth_mode", "system")
        eng = engine.ServerEngine(store)
        session = FakeSession(session_type="wayland", display="wayland-0")
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch.object(engine, "detect_pam_service", return_value="tigervnc"), \
                mock.patch.object(engine, "current_username", return_value="tester"):
            cmd = eng.build_command(session)
        self.assertEqual(cmd[0], "/usr/bin/w0vncserver")
        self.assertEqual(cmd[cmd.index("-SecurityTypes") + 1], "TLSPlain,TLSVnc")
        self.assertEqual(cmd[cmd.index("-PAMService") + 1], "tigervnc")
        self.assertEqual(cmd[cmd.index("-PlainUsers") + 1], "tester")

    def test_build_command_wayland_missing_binary(self):
        store = self._make_store()
        eng = engine.ServerEngine(store)
        session = FakeSession(session_type="wayland", display="wayland-0")
        with mock.patch.object(
            engine,
            "find_binary",
            side_effect=lambda n: "/usr/bin/x0vncserver" if n == "x0vncserver" else None,
        ):
            with self.assertRaises(engine.EngineError) as ctx:
                eng.build_command(session)
        self.assertIn("w0vncserver", str(ctx.exception))

    def test_build_command_system_auth_missing_pam(self):
        store = self._make_store()
        store.set("auth_mode", "system")
        eng = engine.ServerEngine(store)
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch.object(engine, "detect_pam_service", return_value=None):
            with self.assertRaises(engine.EngineError):
                eng.build_command(FakeSession())

    def test_build_command_unsupported_session(self):
        store = self._make_store()
        eng = engine.ServerEngine(store)
        with self.assertRaises(engine.EngineError):
            eng.build_command(FakeSession(supported=False))

    def test_tail_clear_log(self):
        store = self._make_store()
        eng = engine.ServerEngine(store)
        eng.log("hello")
        self.assertIn("hello", eng.tail_log())
        eng.clear_log()
        self.assertEqual(eng.tail_log(), "")

    def test_bundled_mode_omits_wrapper_flags(self):
        store = self._make_store()
        eng = engine.ServerEngine(store)
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch.dict(os.environ, {"FREEVNC_BUNDLED": "1"}):
            cmd = eng.build_command(FakeSession())
        self.assertNotIn("-fg", cmd)
        self.assertNotIn("-verbose", cmd)

    def test_clean_subprocess_env_removes_internal_libs(self):
        env = {"LD_LIBRARY_PATH": "/tmp/foo/_internal:/opt/lib:/tmp/bar", "DISPLAY": ":9"}
        with mock.patch.dict(os.environ, env, clear=True):
            cleaned = paths.clean_subprocess_env()
            self.assertEqual(cleaned.get("LD_LIBRARY_PATH"), "/opt/lib:/tmp/bar")
            self.assertEqual(cleaned.get("DISPLAY"), ":9")
        with mock.patch.dict(os.environ, {"LD_LIBRARY_PATH": "/x/_internal"}, clear=True):
            cleaned = paths.clean_subprocess_env({"DISPLAY": ":0"})
            self.assertNotIn("LD_LIBRARY_PATH", cleaned)
            self.assertEqual(cleaned.get("DISPLAY"), ":0")


if __name__ == "__main__":
    unittest.main()
