"""Tests for file-drop configuration and the endpoint TLS certificate."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from app import config
from app.filedrop import cert


def _san_text(cert_path: Path) -> str:
    proc = subprocess.run(
        ["openssl", "x509", "-in", str(cert_path), "-noout", "-ext", "subjectAltName"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


class FileDropConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._old_env = {}
        for key, val in {
            "FREEVNC_CONFIG_DIR": str(self.tmp / "cfg"),
            "DBUS_SESSION_BUS_ADDRESS": None,
        }.items():
            self._old_env[key] = os.environ.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self.config = config.ConfigStore()

    def tearDown(self) -> None:
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self._tmp.cleanup()

    def _cfg(self) -> dict:
        return {
            "enabled": True,
            "port": 5902,
            "target_dir": str(self.tmp / "inbox"),
            "policy": "ask",
            "token": "filedrop-secret-123",
        }

    def test_defaults_when_absent(self) -> None:
        cfg = self.config.filedrop_config()
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["port"], 5902)
        self.assertEqual(cfg["policy"], "auto")
        self.assertEqual(cfg["token"], "")
        self.assertTrue(cfg["target_dir"].endswith("Downloads"))
        self.assertTrue(cfg["cert_path"].endswith("filedrop-cert.pem"))
        self.assertTrue(cfg["key_path"].endswith("filedrop-key.pem"))

    def test_roundtrip_through_configstore(self) -> None:
        self.config.save_filedrop(self._cfg())
        reloaded = config.ConfigStore().filedrop_config()
        self.assertTrue(reloaded["enabled"])
        self.assertEqual(reloaded["port"], 5902)
        self.assertEqual(reloaded["target_dir"], str(self.tmp / "inbox"))
        self.assertEqual(reloaded["policy"], "ask")
        self.assertEqual(reloaded["token"], "filedrop-secret-123")

    def test_save_is_0600(self) -> None:
        self.config.save_filedrop(self._cfg())
        self.assertEqual(self.config.path.stat().st_mode & 0o777, 0o600)

    def test_reset_clears_filedrop(self) -> None:
        self.config.save_filedrop(self._cfg())
        self.config.reset()
        cfg = self.config.filedrop_config()
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["token"], "")

    def test_cert_sans_include_tunnel_host_when_enabled(self) -> None:
        self.assertNotIn("relay.example.com", self.config.filedrop_cert_sans())
        self.config.set("tunnel", {"server_host": "relay.example.com"})
        self.assertIn("relay.example.com", self.config.filedrop_cert_sans())
        self.config.clear_tunnel()
        self.assertNotIn("relay.example.com", self.config.filedrop_cert_sans())

    def test_ensure_filedrop_cert_generates_with_sans(self) -> None:
        self.config.save_filedrop(self._cfg())
        cert_path, key_path = self.config.ensure_filedrop_cert()
        self.assertTrue(Path(cert_path).is_file())
        self.assertTrue(Path(key_path).is_file())
        sans = _san_text(Path(cert_path))
        self.assertIn("DNS:localhost", sans)
        self.assertIn("127.0.0.1", sans)
        self.assertEqual(Path(key_path).stat().st_mode & 0o777, 0o600)

    def test_ensure_filedrop_cert_is_idempotent(self) -> None:
        self.config.save_filedrop(self._cfg())
        cert_path, _ = self.config.ensure_filedrop_cert()
        first = Path(cert_path).read_bytes()
        self.config.ensure_filedrop_cert()
        self.assertEqual(Path(cert_path).read_bytes(), first)


class FileDropCertTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.tls = self.tmp / "tls"
        self.tls.mkdir()
        self.cert = self.tls / "filedrop-cert.pem"
        self.key = self.tls / "filedrop-key.pem"

    def test_endpoint_cert_has_sans(self) -> None:
        cert.make_endpoint_cert(self.cert, self.key, ["relay.example.com"])
        sans = _san_text(self.cert)
        self.assertIn("DNS:localhost", sans)
        self.assertIn("127.0.0.1", sans)
        self.assertIn("DNS:relay.example.com", sans)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)

    def test_endpoint_cert_does_not_touch_vnc_cert(self) -> None:
        vnc_cert = self.tls / "cert.pem"
        vnc_key = self.tls / "key.pem"
        vnc_cert.write_text("sentinel-cert", encoding="utf-8")
        vnc_key.write_text("sentinel-key", encoding="utf-8")
        cert.make_endpoint_cert(self.cert, self.key, [])
        self.assertEqual(vnc_cert.read_text(encoding="utf-8"), "sentinel-cert")
        self.assertEqual(vnc_key.read_text(encoding="utf-8"), "sentinel-key")

    def test_ensure_skips_existing(self) -> None:
        cert.ensure_endpoint_cert(self.cert, self.key, ["relay.example.com"])
        first = self.cert.read_bytes()
        cert.ensure_endpoint_cert(self.cert, self.key, ["relay.example.com"])
        self.assertEqual(self.cert.read_bytes(), first)

    def test_ensure_regenerates_when_sans_change(self) -> None:
        cert.ensure_endpoint_cert(self.cert, self.key, ["relay.example.com"])
        first = self.cert.read_bytes()
        cert.ensure_endpoint_cert(self.cert, self.key, ["other.example.com"])
        self.assertNotEqual(self.cert.read_bytes(), first)
        self.assertIn("DNS:other.example.com", _san_text(self.cert))


if __name__ == "__main__":
    unittest.main()