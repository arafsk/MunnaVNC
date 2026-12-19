"""Tests for the draft file-drop client harness (RFB announcement + offers/tus)."""

from __future__ import annotations

import ssl
import struct
import tempfile
import unittest
from pathlib import Path

from app.filedrop import cert
from app.filedrop.endpoint import FileDropEndpoint
from tests.draft_client import (
    DraftClient,
    FakeDraftServer,
    build_rect,
    entry_for_path,
)


class DraftClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.inbox = self.tmp / "inbox"
        self.inbox.mkdir()
        self.tls = self.tmp / "tls"
        self.tls.mkdir()
        self.cert = self.tls / "cert.pem"
        self.key = self.tls / "key.pem"
        cert.make_endpoint_cert(self.cert, self.key, ["localhost", "127.0.0.1"])
        self.ctx = ssl.create_default_context(cafile=str(self.cert))
        self.endpoint: FileDropEndpoint | None = None

    def tearDown(self) -> None:
        if self.endpoint is not None:
            self.endpoint.stop()
        self._tmp.cleanup()

    def _start_endpoint(self) -> FileDropEndpoint:
        self.endpoint = FileDropEndpoint(
            {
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
        )
        self.endpoint.start()
        return self.endpoint

    def _fake_and_client(self):
        endpoint = self._start_endpoint()
        endpoint_url = f"https://127.0.0.1:{endpoint.port}/"
        fake = FakeDraftServer(endpoint_url, "test-token").start()
        client = DraftClient("127.0.0.1", fake.port, http_context=self.ctx)
        client.connect()
        client.read_endpoint()
        return endpoint, fake, client

    def test_build_rect_layout(self) -> None:
        url = "https://example.invalid/desktop/"
        token = "tok-123"
        expected = b"".join(
            [
                bytes([1, 0]),
                struct.pack(">H", 0),
                struct.pack(">H", len("file-drop")),
                b"file-drop",
                struct.pack(">H", len(url)),
                url.encode(),
                struct.pack(">H", len(token)),
                token.encode(),
            ]
        )
        self.assertEqual(build_rect(url, token, flags=0), expected)

    def test_build_rect_samehost_flag(self) -> None:
        self.assertEqual(build_rect("https://e/", "t", flags=1)[1], 1)

    def test_read_endpoint_announcement(self) -> None:
        endpoint = self._start_endpoint()
        endpoint_url = f"https://127.0.0.1:{endpoint.port}/"
        fake = FakeDraftServer(endpoint_url, "test-token").start()
        client = DraftClient("127.0.0.1", fake.port)
        client.connect()
        self.addCleanup(client.close)
        url, token, flags = client.read_endpoint()
        self.assertEqual(url, endpoint_url)
        self.assertEqual(token, "test-token")
        self.assertEqual(flags, 0)
        self.assertIn(0x46445031, fake.seen_encodings)
        client.close()

    def test_offer_and_upload_end_to_end(self) -> None:
        endpoint, fake, client = self._fake_and_client()
        self.addCleanup(client.close)
        source = self.tmp / "hello.txt"
        source.write_bytes(b"hello draft")
        response = client.send_offers([entry_for_path(source)])
        entry = response["files"][0]
        self.assertEqual(entry["result"], "accept")
        client.upload_tus(source, entry["upload"]["url"])
        self.assertEqual((self.inbox / "hello.txt").read_bytes(), b"hello draft")
        self.assertEqual(endpoint.received[-1]["name"], "hello.txt")

    def test_chunked_upload_completes(self) -> None:
        endpoint, fake, client = self._fake_and_client()
        self.addCleanup(client.close)
        source = self.tmp / "chunked.bin"
        source.write_bytes(b"0123456789")
        response = client.send_offers([entry_for_path(source)])
        entry = response["files"][0]
        client.upload_tus(source, entry["upload"]["url"], chunk_size=4)
        self.assertEqual((self.inbox / "chunked.bin").read_bytes(), b"0123456789")

    def test_vencrypt_tls_vnc_auth(self) -> None:
        endpoint = self._start_endpoint()
        endpoint_url = f"https://127.0.0.1:{endpoint.port}/"
        fake = FakeDraftServer(
            endpoint_url,
            "test-token",
            password="TestPass12",
            cert_path=str(self.cert),
            key_path=str(self.key),
        ).start()
        client = DraftClient("127.0.0.1", fake.port, password="TestPass12")
        client.connect()
        self.addCleanup(client.close)
        url, token, flags = client.read_endpoint()
        self.assertEqual((url, token), (endpoint_url, "test-token"))
        self.assertEqual(flags, 0)

    def test_vencrypt_wrong_password_rejected(self) -> None:
        endpoint = self._start_endpoint()
        fake = FakeDraftServer(
            f"https://127.0.0.1:{endpoint.port}/",
            "test-token",
            password="TestPass12",
            cert_path=str(self.cert),
            key_path=str(self.key),
        ).start()
        client = DraftClient("127.0.0.1", fake.port, password="WrongPass8")
        with self.assertRaises(RuntimeError):
            client.connect()
        client.close()


if __name__ == "__main__":
    unittest.main()