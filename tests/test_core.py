"""Unit tests for FreeVNC Server core modules (no GUI/display required)."""

from __future__ import annotations

import contextlib
import io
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

from app import audit, auth, config, engine, features, firewall, network, paths, tunnel as tunnel_mod  # noqa: E402
from app import main as app_main  # noqa: E402


class FakeVncPasswdMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        fake = self.bin_dir / "vncpasswd"
        fake.write_text("#!/bin/sh\nprintf '12345678'\n")
        fake.chmod(0o755)
        fake_openssl = self.bin_dir / "openssl"
        fake_openssl.write_text(
            "#!/bin/sh\ncat >/dev/null\nprintf '%s\\n' '"
            + "$6$testsalt$" + "a" * 86 + "'\n"
        )
        fake_openssl.chmod(0o755)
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
        auth.validate_master_password("123456789")
        auth.validate_master_password("x" * 128)
        with self.assertRaises(auth.AuthError):
            auth.validate_master_password("")
        with self.assertRaises(auth.AuthError):
            auth.validate_master_password("x" * 129)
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
        self.assertEqual(len(auth.generate_password(16)), 16)
        with self.assertRaises(ValueError):
            auth.generate_password(3)
        with self.assertRaises(ValueError):
            auth.generate_password(129)

    def test_write_master_hash_0600_and_validation(self):
        out = self.tmp / "master.passwd"
        auth.write_master_hash("LongMasterPass123", out)
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        self.assertTrue(auth.master_hash_file_valid(out))
        self.assertTrue(out.read_text().startswith("$6$testsalt$"))
        bad = self.tmp / "bad.passwd"
        bad.write_text("$6$x\n")
        self.assertFalse(auth.master_hash_file_valid(bad))
        bad.write_text("not-a-hash\n")
        self.assertFalse(auth.master_hash_file_valid(bad))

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
        self.assertEqual(store.get("listen_mode"), "lan")
        self.assertEqual(store.audit_file, store.dir / "audit.log")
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
        self.assertEqual(store.master_auth_scheme(), "vnc")

    def test_set_master_password_validation(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        store.set_master_password("abcd")
        self.assertEqual(store.get_master_password(), "abcd")
        with self.assertRaises(auth.AuthError):
            store.set_master_password("toolongpassword")
        with self.assertRaises(auth.AuthError):
            store.set_master_password("x" * 129)
        self.assertEqual(store.get_master_password(), "abcd")

    def test_long_master_password_bundled_scheme(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        with mock.patch.dict(os.environ, {"FREEVNC_BUNDLED": "1"}):
            store.set_master_password("LongMasterPass123")
            self.assertEqual(store.master_auth_scheme(), "hash")
            self.assertTrue(auth.master_hash_file_valid(store.master_hash_file))
            self.assertFalse(store.password_file.exists())
            self.assertEqual(store.get_master_password(), "LongMasterPass123")
            self.assertEqual(
                stat.S_IMODE(store.master_hash_file.stat().st_mode), 0o600
            )
            store.set_master_password("abcd")
            self.assertEqual(store.master_auth_scheme(), "vnc")
            self.assertTrue(auth.vnc_password_file_valid(store.password_file))
            self.assertFalse(store.master_hash_file.exists())

    def test_ensure_repairs_missing_hash_file(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        with mock.patch.dict(os.environ, {"FREEVNC_BUNDLED": "1"}):
            store.set_master_password("LongMasterPass123")
            store.master_hash_file.unlink()
            self.assertEqual(store.ensure_master_password(), "LongMasterPass123")
            self.assertTrue(auth.master_hash_file_valid(store.master_hash_file))

    def test_keyring_storage_and_cached_lookup(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        with mock.patch.object(config.keyring, "store_password", return_value=True) as store_pw, \
                mock.patch.object(config.keyring, "lookup_password", return_value="abcd") as lookup, \
                mock.patch.object(config.keyring, "delete_password") as delete:
            store.set_master_password("abcd")
            self.assertTrue(store_pw.called)
            self.assertIsNone(store.get("master_password"))
            self.assertTrue(store.get("master_password_in_keyring"))
            self.assertEqual(store.get_master_password(), "abcd")
            self.assertEqual(store.get_master_password(), "abcd")
            self.assertEqual(lookup.call_count, 1)
            store.reset()
            self.assertTrue(delete.called)

    def test_keyring_fallback_to_config(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        with mock.patch.object(config.keyring, "store_password", return_value=False):
            store.set_master_password("abcd")
            self.assertEqual(store.get("master_password"), "abcd")
            self.assertFalse(store.get("master_password_in_keyring"))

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
        clipboard = features.get_feature("clipboard_sync")
        self.assertIsNotNone(clipboard)
        if clipboard is None:
            self.fail("clipboard_sync feature missing")
        self.assertEqual(clipboard.status, "active")
        self.assertEqual(clipboard.title, "Clipboard sync")
        self.assertIn("X11", clipboard.description)
        self.assertIn("Wayland", clipboard.description)
        self.assertNotIn("clipboard_sync", features.coming_soon_ids())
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

    def test_build_command_tunneled_filedrop_announces_public_url(self):
        store = self._make_store()
        store.set("port", 5900)
        store.save_filedrop(
            {
                "enabled": True,
                "port": 5902,
                "target_dir": str(self.tmp / "inbox"),
                "policy": "auto",
                "token": "fd-token-123",
            }
        )
        store.save_tunnel_config(
            config.TunnelConfig(
                enabled=True,
                server_host="relay.example.com",
                server_port=2333,
                public_port=5901,
                transport="noise",
                token="tok-test-123",
                vnc_port=5900,
                file_port=5992,
            )
        )
        eng = engine.ServerEngine(store)
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"):
            cmd = eng.build_command(FakeSession())
        value = cmd[cmd.index("-FileDropEndpoint") + 1]
        self.assertEqual(value, "https://relay.example.com:5992/ fd-token-123")
        self.assertNotIn("samehost", value)

    def test_build_command_local_filedrop_uses_samehost(self):
        store = self._make_store()
        store.set("port", 5900)
        store.save_filedrop(
            {
                "enabled": True,
                "port": 5902,
                "target_dir": str(self.tmp / "inbox"),
                "policy": "auto",
                "token": "fd-token-123",
            }
        )
        eng = engine.ServerEngine(store)
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"):
            cmd = eng.build_command(FakeSession())
        value = cmd[cmd.index("-FileDropEndpoint") + 1]
        self.assertEqual(value, "samehost https://127.0.0.1:5902/ fd-token-123")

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

    def test_build_command_hash_scheme_master(self):
        store = self._make_store()
        with mock.patch.dict(os.environ, {"FREEVNC_BUNDLED": "1"}):
            store.set_master_password("LongMasterPass123")
        eng = engine.ServerEngine(store)
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch.dict(os.environ, {"FREEVNC_BUNDLED": "1"}):
            cmd = eng.build_command(FakeSession())
            env = eng.auth_environment()
        self.assertEqual(cmd[cmd.index("-SecurityTypes") + 1], "TLSPlain")
        self.assertEqual(cmd[cmd.index("-PlainUsers") + 1], "master")
        self.assertNotIn("-PasswordFile", cmd)
        self.assertEqual(env, {"FREEVNC_MASTER_HASH_FILE": str(store.master_hash_file)})

    def test_build_command_hash_scheme_system_auth(self):
        store = self._make_store()
        with mock.patch.dict(os.environ, {"FREEVNC_BUNDLED": "1"}):
            store.set_master_password("LongMasterPass123")
        store.set("auth_mode", "system")
        eng = engine.ServerEngine(store)
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"), \
                mock.patch.object(engine, "detect_pam_service", return_value="tigervnc"), \
                mock.patch.object(engine, "current_username", return_value="tester"), \
                mock.patch.dict(os.environ, {"FREEVNC_BUNDLED": "1"}):
            cmd = eng.build_command(FakeSession())
        self.assertEqual(cmd[cmd.index("-SecurityTypes") + 1], "TLSPlain")
        self.assertEqual(cmd[cmd.index("-PAMService") + 1], "tigervnc")
        self.assertEqual(cmd[cmd.index("-PlainUsers") + 1], "tester,master")
        self.assertNotIn("-PasswordFile", cmd)

    def test_build_command_long_password_requires_bundled_engine(self):
        store = self._make_store()
        store.data["master_password"] = "LongMasterPass123"
        store.data["master_auth_scheme"] = "hash"
        store.save()
        eng = engine.ServerEngine(store)
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"):
            with self.assertRaises(engine.EngineError) as ctx:
                eng.build_command(FakeSession())
        self.assertIn("bundled", str(ctx.exception))

    def test_certificate_fingerprint(self):
        import base64
        import hashlib
        der = b"freevnc-fingerprint-test"
        cert = self.tmp / "cert.pem"
        body = base64.b64encode(der).decode()
        cert.write_text(
            "-----BEGIN CERTIFICATE-----\n" + body + "\n-----END CERTIFICATE-----\n"
        )
        digest = hashlib.sha256(der).hexdigest().upper()
        expected = ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))
        self.assertEqual(engine.certificate_fingerprint(cert), expected)
        cert.write_text("-----BEGIN CERTIFICATE-----\n!!!notbase64!!!\n-----END CERTIFICATE-----\n")
        self.assertEqual(engine.certificate_fingerprint(cert), "")
        self.assertEqual(engine.certificate_fingerprint(self.tmp / "missing.pem"), "")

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

    def test_build_command_hardening_flags_default_lan(self):
        store = self._make_store()
        eng = engine.ServerEngine(store)
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"):
            cmd = eng.build_command(FakeSession())
        self.assertNotIn("-interface", cmd)
        self.assertEqual(cmd[cmd.index("-BlacklistThreshold") + 1], "5")
        self.assertEqual(cmd[cmd.index("-BlacklistTimeout") + 1], "30")

    def test_build_command_localhost_bind_x11(self):
        store = self._make_store()
        store.set("listen_mode", "localhost")
        eng = engine.ServerEngine(store)
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"):
            cmd = eng.build_command(FakeSession())
        self.assertEqual(cmd[cmd.index("-interface") + 1], "127.0.0.1")

    def test_build_command_localhost_bind_wayland(self):
        store = self._make_store()
        store.set("listen_mode", "localhost")
        eng = engine.ServerEngine(store)
        session = FakeSession(session_type="wayland", display="wayland-0")
        with mock.patch.object(engine, "find_binary", side_effect=lambda n: f"/usr/bin/{n}"):
            cmd = eng.build_command(session)
        self.assertEqual(cmd[0], "/usr/bin/w0vncserver")
        self.assertEqual(cmd[cmd.index("-interface") + 1], "127.0.0.1")
        self.assertEqual(cmd[cmd.index("-BlacklistThreshold") + 1], "5")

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

    def test_find_free_port_honors_host(self):
        port = network.find_free_port(45100, 45150, host="127.0.0.1")
        self.assertTrue(network.port_available(port, host="127.0.0.1"))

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


class TestAudit(FakeVncPasswdMixin, unittest.TestCase):
    def test_record_tail_clear_and_permissions(self):
        cfg = self.tmp / "cfg"
        audit.record(cfg, "server_started", "port=5900")
        audit.record(cfg, "auth_mode_changed", "master -> system")
        path = audit.audit_file(cfg)
        self.assertTrue(path.is_file())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        text = audit.tail(cfg)
        self.assertIn("server_started", text)
        self.assertIn("auth_mode_changed", text)
        self.assertEqual(audit.tail(cfg, limit=1).count("\n"), 0)
        audit.clear(cfg)
        self.assertEqual(audit.tail(cfg), "")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)


class TestFirewall(unittest.TestCase):
    def _proc(self, stdout="", stderr="", returncode=0):
        return mock.Mock(stdout=stdout, stderr=stderr, returncode=returncode)

    def test_localhost_mode_needs_no_firewall_rule(self):
        with mock.patch.object(firewall.shutil, "which", side_effect=AssertionError("must not run")):
            info = firewall.detect_firewall(5900, "localhost")
        self.assertEqual(info.tool, "localhost")
        self.assertIsNone(info.command)
        self.assertIn("no firewall", info.summary.lower())

    def test_ufw_active(self):
        with mock.patch.object(
            firewall.shutil, "which", side_effect=lambda n: "/usr/bin/ufw" if n == "ufw" else None
        ), mock.patch.object(firewall, "_run_command", return_value=self._proc(stdout="Status: active\n")):
            info = firewall.detect_firewall(5901)
        self.assertEqual(info.tool, "ufw")
        self.assertEqual(info.state, "active")
        self.assertEqual(info.command, "sudo ufw allow 5901/tcp")

    def test_ufw_permission_denied(self):
        with mock.patch.object(
            firewall.shutil, "which", side_effect=lambda n: "/usr/bin/ufw" if n == "ufw" else None
        ), mock.patch.object(
            firewall,
            "_run_command",
            return_value=self._proc(stderr="ERROR: You need to be root to run this script", returncode=1),
        ):
            info = firewall.detect_firewall(5902)
        self.assertEqual(info.state, "unknown")
        self.assertIn("5902/tcp", info.command or "")

    def test_firewalld_running(self):
        with mock.patch.object(
            firewall.shutil,
            "which",
            side_effect=lambda n: "/usr/bin/firewall-cmd" if n == "firewall-cmd" else None,
        ), mock.patch.object(firewall, "_run_command", return_value=self._proc(stdout="running\n")):
            info = firewall.detect_firewall(5903)
        self.assertEqual(info.tool, "firewalld")
        self.assertEqual(info.state, "active")
        self.assertIn("--add-port=5903/tcp", info.command or "")

    def test_no_firewall_tools(self):
        with mock.patch.object(firewall.shutil, "which", return_value=None):
            info = firewall.detect_firewall(5904)
        self.assertEqual(info.tool, "none")
        self.assertIsNone(info.command)
        self.assertIn("5904", info.summary)


class TestCli(FakeVncPasswdMixin, unittest.TestCase):
    def test_parse_args_headless_and_overrides(self):
        args = app_main.parse_args(["--headless", "--port", "5910", "--listen", "localhost"])
        self.assertTrue(args.headless)
        self.assertEqual(args.port, 5910)
        self.assertEqual(args.listen, "localhost")
        with self.assertRaises(SystemExit):
            app_main.parse_args(["--port", "80"])

    def test_apply_cli_overrides_persists_and_audits(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        args = app_main.parse_args(["--port", "5907", "--listen", "localhost"])
        changed = app_main.apply_cli_overrides(store, args)
        self.assertEqual(changed, ["port", "listen_mode"])
        self.assertEqual(store.get("port"), 5907)
        self.assertEqual(store.get("listen_mode"), "localhost")
        text = audit.tail(store.dir)
        self.assertIn("cli_port_override", text)
        self.assertIn("cli_listen_override", text)

    def test_run_headless_unsupported_session(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        with mock.patch.object(app_main, "detect_session", return_value=FakeSession(supported=False)):
            code = app_main.run_headless(store, engine.ServerEngine(store))
        self.assertEqual(code, 1)

    def test_run_headless_start_failure(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        eng = mock.Mock()
        eng.start.side_effect = engine.EngineError("boom")
        with mock.patch.object(app_main, "detect_session", return_value=FakeSession()), \
                contextlib.redirect_stderr(io.StringIO()):
            code = app_main.run_headless(store, eng)
        self.assertEqual(code, 1)

    def test_run_headless_stops_when_parent_runtime_exits(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        store.set_master_password("abcd")
        store.set("listen_mode", "localhost")
        eng = mock.Mock()
        eng.start.return_value = 5915
        eng.is_running.return_value = True
        # Initial parent is the wrapper (1234); after it dies the app is reparented.
        with mock.patch.object(app_main, "detect_session", return_value=FakeSession()), \
                mock.patch.object(app_main.signal, "signal"), \
                mock.patch.object(app_main.os, "getppid", side_effect=[1234, 1]), \
                contextlib.redirect_stdout(io.StringIO()):
            code = app_main.run_headless(store, eng)
        self.assertEqual(code, 0)
        eng.stop.assert_called_once()

    def test_run_headless_sigterm_stops_engine(self):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        store.set_master_password("abcd")
        store.set("listen_mode", "localhost")
        eng = mock.Mock()
        eng.start.return_value = 5914
        eng.is_running.return_value = True
        handlers = {}

        def fake_signal(sig, handler):
            handlers[sig] = handler

        def fake_sleep(_seconds):
            handlers[app_main.signal.SIGTERM](None, None)

        out = io.StringIO()
        with mock.patch.object(app_main, "detect_session", return_value=FakeSession()), \
                mock.patch.object(app_main.signal, "signal", side_effect=fake_signal), \
                mock.patch.object(app_main.time, "sleep", side_effect=fake_sleep), \
                contextlib.redirect_stdout(out):
            code = app_main.run_headless(store, eng)
        self.assertEqual(code, 0)
        eng.stop.assert_called_once()
        self.assertIn("5914", out.getvalue())
        self.assertNotIn("abcd", out.getvalue())


class HeadlessTunnelTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        shim = self.bin_dir / "rathole"
        shim.write_text("#!/bin/sh\nsleep 30\n")
        shim.chmod(0o755)
        self._old_env = {}
        for key, val in {
            "FREEVNC_CONFIG_DIR": str(self.tmp / "cfg"),
            "FREEVNC_BIN_DIR": str(self.bin_dir),
            "DBUS_SESSION_BUS_ADDRESS": None,
        }.items():
            self._old_env[key] = os.environ.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def tearDown(self):
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self._tmp.cleanup()

    def _enabled_config(self, **overrides):
        store = config.ConfigStore(Path(self.tmp / "cfg"))
        cfg = tunnel_mod.TunnelConfig(
            enabled=True,
            server_host="127.0.0.1",
            server_port=2333,
            public_port=5991,
            transport="tcp",
            token="tok-test",
            vnc_port=5999,
        )
        for key, value in overrides.items():
            setattr(cfg, key, value)
        store.save_tunnel_config(cfg)
        return store

    def test_start_headless_tunnel_starts_process(self):
        store = self._enabled_config()
        proc = app_main._start_headless_tunnel(store)
        self.assertIsNotNone(proc)
        assert proc is not None
        try:
            self.assertTrue(proc.is_running())
            self.assertTrue((Path(self.tmp / "cfg" / "tunnel" / "client.toml")).is_file())
        finally:
            proc.stop()
        self.assertFalse(proc.is_running())

    def test_start_headless_tunnel_disabled_returns_none(self):
        store = self._enabled_config(enabled=False)
        self.assertIsNone(app_main._start_headless_tunnel(store))

    def test_start_headless_tunnel_missing_binary_returns_none(self):
        store = self._enabled_config()
        with mock.patch.object(tunnel_mod, "rathole_binary", return_value=None):
            self.assertIsNone(app_main._start_headless_tunnel(store))

    def _filedrop_store(self, enabled=True, port=0, policy="auto", token="fd-token-123"):
        import socket

        store = config.ConfigStore(Path(self.tmp / "cfg"))
        if port == 0:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
        store.save_filedrop(
            {
                "enabled": enabled,
                "port": port,
                "target_dir": str(self.tmp / "inbox"),
                "policy": policy,
                "token": token,
            }
        )
        store.ensure_filedrop_cert()
        return store

    def test_start_headless_filedrop_starts_and_stops(self):
        store = self._filedrop_store()
        proc = app_main._start_headless_filedrop(store)
        self.assertIsNotNone(proc)
        assert proc is not None
        try:
            self.assertTrue(proc.running)
            self.assertEqual(proc.port, store.filedrop_config()["port"])
        finally:
            proc.stop()
        self.assertFalse(proc.running)

    def test_start_headless_filedrop_disabled_returns_none(self):
        store = self._filedrop_store(enabled=False)
        self.assertIsNone(app_main._start_headless_filedrop(store))

    def test_run_headless_stops_filedrop_on_exit(self):
        store = self._filedrop_store()
        store.set_master_password("abcd")
        store.set("listen_mode", "localhost")
        fake_filedrop = mock.Mock()
        fake_filedrop.running = True
        fake_filedrop.stop = mock.Mock()
        eng = mock.Mock()
        eng.start.return_value = 5915
        eng.is_running.return_value = True
        with mock.patch.object(app_main, "_start_headless_filedrop", return_value=fake_filedrop), \
                mock.patch.object(app_main, "detect_session", return_value=FakeSession()), \
                mock.patch.object(app_main.signal, "signal"), \
                mock.patch.object(app_main.os, "getppid", side_effect=[1234, 1]), \
                contextlib.redirect_stdout(io.StringIO()):
            code = app_main.run_headless(store, eng)
        self.assertEqual(code, 0)
        fake_filedrop.stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()
