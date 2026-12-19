"""Unit tests for tunnel config generation (no GUI/display/rathole required)."""

from __future__ import annotations

import base64
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import config, tunnel  # noqa: E402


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


class FiledropTunnelServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.filedrop = {"enabled": True, "port": 5902, "token": "fd-token-123"}

    def _cfg(self, file_port: int = 5992) -> tunnel.TunnelConfig:
        return tunnel.TunnelConfig(
            enabled=True,
            server_host="relay.example.com",
            server_port=2333,
            public_port=5901,
            transport="noise",
            token="tok-test-123",
            server_private_key=_b64(),
            server_public_key=_b64(),
            vnc_port=5900,
            file_port=file_port,
        )

    def test_client_config_has_vnc_and_file_services(self) -> None:
        client = tunnel.build_client_config(self._cfg(), self.filedrop)
        self.assertIn(f"[client.services.{tunnel.SERVICE_NAME}]", client)
        self.assertIn(f"[client.services.{tunnel.FILE_SERVICE_NAME}]", client)
        self.assertIn("local_addr = \"127.0.0.1:5900\"", client)
        self.assertIn("local_addr = \"127.0.0.1:5902\"", client)
        # The file service shares the tunnel token; the file token stays local.
        self.assertNotIn("fd-token-123", client)

    def test_server_config_has_vnc_and_file_services(self) -> None:
        server = tunnel.build_server_config(self._cfg(), self.filedrop)
        self.assertIn(f"[server.services.{tunnel.SERVICE_NAME}]", server)
        self.assertIn(f"[server.services.{tunnel.FILE_SERVICE_NAME}]", server)
        self.assertIn("bind_addr = \"0.0.0.0:5901\"", server)
        self.assertIn("bind_addr = \"0.0.0.0:5992\"", server)
        self.assertNotIn("fd-token-123", server)

    def test_file_port_defaults_to_5902(self) -> None:
        cfg = self._cfg(file_port=0)
        self.assertIn("local_addr = \"127.0.0.1:5902\"", tunnel.build_client_config(cfg, self.filedrop))
        self.assertIn("bind_addr = \"0.0.0.0:5902\"", tunnel.build_server_config(cfg, self.filedrop))

    def test_disabled_filedrop_omits_file_service(self) -> None:
        disabled = {"enabled": False, "port": 5902, "token": "fd-token-123"}
        client = tunnel.build_client_config(self._cfg(), disabled)
        server = tunnel.build_server_config(self._cfg(), disabled)
        self.assertNotIn(tunnel.FILE_SERVICE_NAME, client)
        self.assertNotIn(tunnel.FILE_SERVICE_NAME, server)
        self.assertIn(tunnel.SERVICE_NAME, client)
        self.assertIn(tunnel.SERVICE_NAME, server)

    def test_write_tunnel_configs_includes_file_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client_path, server_path = tunnel.write_tunnel_configs(
                self._cfg(), tmp, self.filedrop
            )
            self.assertIn(tunnel.FILE_SERVICE_NAME, client_path.read_text())
            self.assertIn(tunnel.FILE_SERVICE_NAME, server_path.read_text())
            self.assertIn("127.0.0.1:5902", client_path.read_text())
            self.assertIn("0.0.0.0:5992", server_path.read_text())

    def test_no_filedrop_argument_still_single_service(self) -> None:
        client = tunnel.build_client_config(self._cfg())
        server = tunnel.build_server_config(self._cfg())
        self.assertNotIn(tunnel.FILE_SERVICE_NAME, client)
        self.assertNotIn(tunnel.FILE_SERVICE_NAME, server)


class TunnelProcessTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        self.shim_log = self.bin_dir / "shim.log"
        shim = self.bin_dir / "rathole"
        shim.write_text(
            "#!/bin/sh\n"
            f'echo "ARGS:$@" >> "{self.shim_log}"\n'
            f'echo "LD_LIBRARY_PATH=$LD_LIBRARY_PATH" >> "{self.shim_log}"\n'
            "sleep 30\n"
        )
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
        self.proc = tunnel.TunnelProcess(self.tmp / "cfg")

    def tearDown(self) -> None:
        try:
            self.proc.stop()
        except Exception:
            pass
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self._tmp.cleanup()

    def _tcp_cfg(self) -> tunnel.TunnelConfig:
        return tunnel.TunnelConfig(
            enabled=True,
            server_host="127.0.0.1",
            server_port=2333,
            public_port=5991,
            transport="tcp",
            token="tok-test",
            vnc_port=5999,
        )

    def _client_config(self) -> Path:
        cfg = self._tcp_cfg()
        client_path, _ = tunnel.write_tunnel_configs(cfg, self.tmp / "tunnel")
        return client_path

    def test_start_runs_rathole_with_config(self) -> None:
        self.proc.start(self._tcp_cfg(), self._client_config())
        try:
            self.assertTrue(self.proc.is_running())
            self.assertIsNotNone(self.proc.pid())
            self.assertEqual(self.proc.status(), "running")
            self.assertIn(str(self._client_config()), self.shim_log.read_text())
        finally:
            self.proc.stop()

    def test_child_env_does_not_leak_internal(self) -> None:
        self.proc.start(self._tcp_cfg(), self._client_config())
        try:
            env_line = [
                line
                for line in self.shim_log.read_text().splitlines()
                if line.startswith("LD_LIBRARY_PATH=")
            ][0]
            self.assertNotIn("_internal", env_line)
        finally:
            self.proc.stop()

    def test_stop_terminates_process(self) -> None:
        self.proc.start(self._tcp_cfg(), self._client_config())
        pid = int(self.proc.pid() or 0)
        self.proc.stop()
        self.assertFalse(self.proc.is_running())
        self.assertIsNone(self.proc.pid())
        deadline = time.time() + 3
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                break
            time.sleep(0.05)
        else:
            self.fail("rathole shim still alive after stop")

    def test_tail_log_records_lifecycle(self) -> None:
        self.proc.start(self._tcp_cfg(), self._client_config())
        self.proc.stop()
        log = self.proc.tail_log(100)
        self.assertIn("Starting rathole client", log)
        self.assertIn("Tunnel stopped", log)

    def test_start_without_rathole_binary_raises(self) -> None:
        from unittest import mock

        with mock.patch.object(tunnel, "rathole_binary", return_value=None):
            with self.assertRaises(RuntimeError):
                self.proc.start(self._tcp_cfg(), self._client_config())


class TunnelConfigPersistenceTests(unittest.TestCase):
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

    def _cfg(self) -> tunnel.TunnelConfig:
        return tunnel.TunnelConfig(
            enabled=True,
            server_host="relay.example.com",
            server_port=2333,
            public_port=5901,
            transport="noise",
            token="tok-secret-123",
            server_private_key="priv-key-b64",
            server_public_key="pub-key-b64",
            vnc_port=5900,
            auto_start=False,
        )

    def test_defaults_when_absent(self) -> None:
        cfg = self.config.tunnel_config()
        self.assertFalse(cfg.enabled)
        self.assertEqual(cfg.transport, "noise")
        self.assertEqual(cfg.server_port, 2333)
        self.assertEqual(cfg.public_port, 5901)
        self.assertEqual(cfg.vnc_port, 5900)
        self.assertEqual(cfg.token, "")

    def test_roundtrip_through_configstore(self) -> None:
        cfg = self._cfg()
        self.config.save_tunnel_config(cfg)
        reloaded = config.ConfigStore().tunnel_config()
        self.assertTrue(reloaded.enabled)
        self.assertEqual(reloaded.server_host, "relay.example.com")
        self.assertEqual(reloaded.server_port, 2333)
        self.assertEqual(reloaded.public_port, 5901)
        self.assertEqual(reloaded.token, "tok-secret-123")
        self.assertEqual(reloaded.server_private_key, "priv-key-b64")
        self.assertEqual(reloaded.server_public_key, "pub-key-b64")
        self.assertEqual(reloaded.vnc_port, 5900)
        self.assertFalse(reloaded.auto_start)

    def test_vnc_port_tracks_server_port(self) -> None:
        self.config.set("port", 5910)
        self.config.save_tunnel_config(self._cfg())
        self.assertEqual(self.config.tunnel_config().vnc_port, 5910)

    def test_save_is_0600(self) -> None:
        self.config.save_tunnel_config(self._cfg())
        mode = self.config.path.stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_reset_clears_tunnel(self) -> None:
        self.config.save_tunnel_config(self._cfg())
        self.config.reset()
        cfg = self.config.tunnel_config()
        self.assertFalse(cfg.enabled)
        self.assertEqual(cfg.token, "")
        self.assertIsNone(cfg.server_private_key)


if __name__ == "__main__":
    unittest.main()
