"""Unit tests for tunnel config generation (no GUI/display/rathole required)."""

from __future__ import annotations

import base64
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import tunnel  # noqa: E402


def _b64(n: int = 32) -> str:
    return base64.b64encode(os.urandom(n)).decode("ascii")


class TunnelConfigGenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = tunnel.TunnelConfig(
            enabled=True,
            server_host="relay.example.com",
            server_port=2333,
            public_port=5901,
            transport="noise",
            token="tok-test-123",
            server_private_key=_b64(),
            server_public_key=_b64(),
            vnc_port=5900,
        )

    def test_client_config_has_no_server_private_key(self) -> None:
        client = tunnel.build_client_config(self.cfg)
        self.assertIn("remote_public_key", client)
        self.assertIn(self.cfg.server_public_key, client)
        self.assertNotIn(self.cfg.server_private_key, client)
        self.assertIn("tok-test-123", client)
        self.assertIn("freevnc", client)
        self.assertIn("127.0.0.1:5900", client)
        self.assertIn("relay.example.com:2333", client)

    def test_server_config_contains_private_key(self) -> None:
        server = tunnel.build_server_config(self.cfg)
        self.assertIn("local_private_key", server)
        self.assertIn("tok-test-123", server)
        self.assertIn("freevnc", server)
        self.assertIn("5901", server)
        # The client's pinned public key is not part of the server config's noise block.
        self.assertNotIn(self.cfg.server_public_key, server.split("[server.transport.noise]")[1].split("[server.services]")[0])

    def test_systemd_unit_has_no_token(self) -> None:
        unit = tunnel.build_systemd_unit(self.cfg)
        self.assertIn("ExecStart", unit)
        self.assertIn("rathole server", unit)
        self.assertIn("Restart=always", unit)
        self.assertNotIn("tok-test-123", unit)

    def test_tcp_transport_omits_noise_keys(self) -> None:
        cfg = tunnel.TunnelConfig(
            enabled=True,
            server_host="relay.example.com",
            server_port=2333,
            public_port=5901,
            transport="tcp",
            token="tok-test-123",
            server_private_key=None,
            server_public_key=None,
            vnc_port=5900,
        )
        self.assertNotIn("private_key", tunnel.build_client_config(cfg))
        self.assertNotIn("private_key", tunnel.build_server_config(cfg))

    def test_generators_produce_valid_material(self) -> None:
        token = tunnel.generate_token()
        self.assertGreaterEqual(len(token), 32)
        rathole = tunnel.rathole_binary()
        if not rathole:
            self.skipTest("rathole binary not available for --genkey test")
        priv, pub = tunnel.generate_noise_keypair(rathole)
        self.assertEqual(len(base64.b64decode(priv)), 32)
        self.assertEqual(len(base64.b64decode(pub)), 32)
        self.assertNotEqual(priv, pub)

    def test_noise_without_server_public_key_raises(self) -> None:
        cfg = tunnel.TunnelConfig(
            enabled=True,
            server_host="relay.example.com",
            server_port=2333,
            public_port=5901,
            transport="noise",
            token="tok-test-123",
            server_private_key=_b64(),
            server_public_key=None,
            vnc_port=5900,
        )
        with self.assertRaises(ValueError):
            tunnel.build_client_config(cfg)


if __name__ == "__main__":
    unittest.main()
