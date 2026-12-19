"""Tests for file-drop configuration and the endpoint TLS certificate."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from app import config, engine
from app.engine import ServerEngine, SessionInfo
from app.filedrop import cert
from app.filedrop.endpoint import FileDropEndpoint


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

    def test_bind_host_follows_listen_mode(self) -> None:
        self.config.set("listen_mode", "localhost")
        self.assertEqual(self.config.filedrop_config()["bind_host"], "127.0.0.1")
        self.config.set("listen_mode", "lan")
        self.assertEqual(self.config.filedrop_config()["bind_host"], "0.0.0.0")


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


def test_bind_host_follows_listen_mode(self) -> None:
        self.config.set("listen_mode", "localhost")
        self.assertEqual(self.config.filedrop_config()["bind_host"], "127.0.0.1")
        self.config.set("listen_mode", "lan")
        self.assertEqual(self.config.filedrop_config()["bind_host"], "0.0.0.0")


class FileDropEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._endpoints: list[FileDropEndpoint] = []
        self.inbox = self.tmp / "inbox"
        self.inbox.mkdir()
        self.tls = self.tmp / "tls"
        self.tls.mkdir()
        self.cert = self.tls / "cert.pem"
        self.key = self.tls / "key.pem"
        cert.make_endpoint_cert(self.cert, self.key, ["localhost", "127.0.0.1"])
        self.ctx = ssl.create_default_context(cafile=str(self.cert))

    def _start(self, **overrides) -> FileDropEndpoint:
        cfg = {
            "port": 0,
            "bind_host": "127.0.0.1",
            "target_dir": str(self.inbox),
            "policy": "auto",
            "token": "test-token",
            "cert_path": str(self.cert),
            "key_path": str(self.key),
            "max_file": 1024 * 1024,
            "max_total": 4 * 1024 * 1024,
        }
        cfg.update(overrides)
        endpoint = FileDropEndpoint(cfg)
        endpoint.start()
        self._endpoints.append(endpoint)
        return endpoint

    def tearDown(self) -> None:
        for endpoint in reversed(self._endpoints):
            endpoint.stop()
        self._tmp.cleanup()

    def _request(self, endpoint, method, path, body=None, token="test-token", headers=None):
        if not path.startswith("/"):
            path = "/" + path
        url = f"https://127.0.0.1:{endpoint.port}{path}"
        extra_headers = dict(headers or {})
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode()
            extra_headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        else:
            data = None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {token}")
        for key, value in extra_headers.items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=5) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as exc:
            try:
                return (
                    exc.code,
                    {k.lower(): v for k, v in exc.headers.items()},
                    exc.read(),
                )
            finally:
                exc.close()

    def _offer(self, endpoint, name, content, token="test-token"):
        body = {
            "files": [
                {
                    "name": name,
                    "size": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "type": "application/octet-stream",
                }
            ]
        }
        return self._request(endpoint, "POST", "/offers", body, token=token)

    def _upload(self, endpoint, url, content, offset=0):
        return self._request(
            endpoint,
            "PATCH",
            url,
            body=content[offset:],
            headers={"Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream"},
        )

    def test_offer_accept_and_upload(self) -> None:
        endpoint = self._start()
        status, _, body = self._offer(endpoint, "hello.txt", b"hello file")
        self.assertEqual(status, 200)
        entry = json.loads(body)["files"][0]
        self.assertEqual(entry["result"], "accept")
        upload_url = entry["upload"]["url"]
        head_status, head_headers, _ = self._request(
            endpoint, "HEAD", upload_url, headers={"Tus-Resumable": "1.0.0"}
        )
        self.assertEqual(head_status, 200)
        self.assertEqual(head_headers["upload-offset"], "0")
        self.assertEqual(head_headers["upload-length"], str(len(b"hello file")))
        patch_status, patch_headers, _ = self._upload(endpoint, upload_url, b"hello file")
        self.assertEqual(patch_status, 204)
        self.assertEqual(patch_headers["upload-offset"], str(len(b"hello file")))
        self.assertEqual((self.inbox / "hello.txt").read_bytes(), b"hello file")

    def test_wrong_token_rejected(self) -> None:
        endpoint = self._start()
        status, _, _ = self._offer(endpoint, "a.txt", b"a", token="wrong")
        self.assertEqual(status, 401)

    def test_duplicate_offer_is_known(self) -> None:
        endpoint = self._start()
        first = json.loads(self._offer(endpoint, "a.txt", b"same")[2])["files"][0]
        self.assertEqual(first["result"], "accept")
        self._upload(endpoint, first["upload"]["url"], b"same")
        second = json.loads(self._offer(endpoint, "a-copy.txt", b"same")[2])["files"][0]
        self.assertEqual(second["result"], "known")
        self.assertTrue((self.inbox / "a.txt").is_file())
        self.assertFalse((self.inbox / "a-copy.txt").exists())

    def test_resume_after_interruption(self) -> None:
        endpoint = self._start()
        entry = json.loads(self._offer(endpoint, "resume.bin", b"0123456789")[2])["files"][0]
        self._request(
            endpoint,
            "PATCH",
            entry["upload"]["url"],
            body=b"01234",
            headers={"Tus-Resumable": "1.0.0"},
        )
        _, head_headers, _ = self._request(
            endpoint, "HEAD", entry["upload"]["url"], headers={"Tus-Resumable": "1.0.0"}
        )
        self.assertEqual(head_headers["upload-offset"], "5")
        self._upload(endpoint, entry["upload"]["url"], b"0123456789", offset=5)
        self.assertEqual((self.inbox / "resume.bin").read_bytes(), b"0123456789")

    def test_hash_mismatch_discards(self) -> None:
        endpoint = self._start()
        entry = json.loads(self._offer(endpoint, "bad.bin", b"12345")[2])["files"][0]
        status, _, _ = self._upload(endpoint, entry["upload"]["url"], b"XXXXX")
        self.assertEqual(status, 460)
        self.assertEqual([p for p in self.inbox.iterdir() if p.is_file()], [])
        self.assertEqual(list((self.inbox / ".filedrop-tmp").iterdir()), [])

    def test_path_traversal_rejected(self) -> None:
        endpoint = self._start()
        status, _, body = self._offer(endpoint, "../evil.txt", b"evil")
        self.assertEqual(status, 200)
        entry = json.loads(body)["files"][0]
        self.assertEqual(entry["result"], "reject")
        self.assertFalse((self.tmp / "evil.txt").exists())

    def test_collision_renamed(self) -> None:
        endpoint = self._start()
        (self.inbox / "hello.txt").write_text("old", encoding="utf-8")
        entry = json.loads(self._offer(endpoint, "hello.txt", b"new")[2])["files"][0]
        self._upload(endpoint, entry["upload"]["url"], b"new")
        self.assertEqual((self.inbox / "hello.txt").read_text(encoding="utf-8"), "old")
        renamed = [p for p in self.inbox.iterdir() if p.name.startswith("hello (") and p.suffix == ".txt"]
        self.assertEqual(len(renamed), 1)
        self.assertEqual(renamed[0].read_bytes(), b"new")

    def test_unwritable_target_rejected(self) -> None:
        blocker = self.tmp / "blocker"
        blocker.write_text("x", encoding="utf-8")
        endpoint = self._start(target_dir=str(blocker / "inbox"))
        entry = json.loads(self._offer(endpoint, "x.txt", b"x")[2])["files"][0]
        self.assertEqual(entry["result"], "reject")
        self.assertIn("writable", entry["reason"].lower())

    def test_file_size_cap(self) -> None:
        endpoint = self._start(max_file=4)
        entry = json.loads(self._offer(endpoint, "big.bin", b"12345")[2])["files"][0]
        self.assertEqual(entry["result"], "reject")
        self.assertIn("size", entry["reason"].lower())

    def test_events_stream_opens(self) -> None:
        endpoint = self._start()
        req = urllib.request.Request(
            f"https://127.0.0.1:{endpoint.port}/events", headers={"Authorization": "Bearer test-token"}
        )
        with urllib.request.urlopen(req, context=self.ctx, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.headers["Content-Type"])
            self.assertTrue(resp.readline().startswith(b":"))


class FileDropEngineCommandTests(unittest.TestCase):
    """engine.build_command() passes the endpoint only when file drop is on."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._old_config_dir = os.environ.get("FREEVNC_CONFIG_DIR")
        os.environ["FREEVNC_CONFIG_DIR"] = str(self.tmp / "cfg")
        self.config = config.ConfigStore()
        self.config.set("port", 5900)
        self.config.set("auth_mode", "master")
        self.config.set("master_password", "abcd")
        self.engine = ServerEngine(self.config)
        self._orig_detect = engine.detect_session
        engine.detect_session = lambda: SessionInfo("x11", ":99", True, "")
        self.addCleanup(setattr, engine, "detect_session", self._orig_detect)

    def tearDown(self) -> None:
        if self._old_config_dir is None:
            os.environ.pop("FREEVNC_CONFIG_DIR", None)
        else:
            os.environ["FREEVNC_CONFIG_DIR"] = self._old_config_dir
        self._tmp.cleanup()

    def _cmd(self) -> list[str]:
        if shutil.which("x0vncserver") is None:
            self.skipTest("x0vncserver not installed")
        return self.engine.build_command()

    def test_no_parameter_when_disabled(self) -> None:
        self.config.set("filedrop", {"enabled": False})
        self.assertNotIn("-FileDropEndpoint", self._cmd())

    def test_parameter_when_enabled(self) -> None:
        self.config.save_filedrop(
            {
                "enabled": True,
                "port": 5902,
                "target_dir": str(self.tmp / "inbox"),
                "policy": "auto",
                "token": "engine-token-123",
            }
        )
        cmd = self._cmd()
        idx = cmd.index("-FileDropEndpoint")
        self.assertEqual(
            cmd[idx + 1], "samehost https://127.0.0.1:5902/ engine-token-123"
        )

    def test_parameter_withdrawn_without_token(self) -> None:
        self.config.save_filedrop(
            {
                "enabled": True,
                "port": 5902,
                "target_dir": str(self.tmp / "inbox"),
                "policy": "auto",
                "token": "",
            }
        )
        self.assertNotIn("-FileDropEndpoint", self._cmd())


if __name__ == "__main__":
    unittest.main()