"""HTTPS endpoint implementing the draft file-drop offers and tus uploads."""

from __future__ import annotations

import json
import logging
import os
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from .tus import TusUploadStore

log = logging.getLogger("freévnc.filedrop")

HEX_DIGITS = set("0123456789abcdef")


class FileDropEndpoint:
    def __init__(
        self,
        cfg: dict,
        decider: Callable[[dict], bool] | None = None,
    ):
        self.cfg = cfg
        self.token = str(cfg["token"])
        self.target_dir = Path(cfg["target_dir"])
        self.policy = str(cfg.get("policy", "auto"))
        self.decider = decider
        self.store = TusUploadStore(
            self.target_dir,
            int(cfg.get("max_file", 2 * 1024 * 1024 * 1024)),
            int(cfg.get("max_total", 4 * 1024 * 1024 * 1024)),
        )
        self.port = int(cfg.get("port", 0))
        self.bind_host = str(cfg.get("bind_host", "0.0.0.0"))
        self.last_error: str | None = None
        self.received: list[dict] = []
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cfg["cert_path"], self.cfg["key_path"])
        server = _Server(
            (self.bind_host, self.port), _Handler, self
        )
        server.socket = context.wrap_socket(server.socket, server_side=True)
        self._server = server
        self.port = server.server_port
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()
        log.info(
            "File-drop endpoint listening on https://%s:%s/",
            self.bind_host,
            self.port,
        )

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self.store.abort_all()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def handle_offers(self, payload: dict) -> dict:
        results = []
        files = payload.get("files")
        if files is None:
            files = []
        if not isinstance(files, list):
            files = []
        for entry in files:
            if not isinstance(entry, dict):
                results.append({"result": "reject", "reason": "Invalid file entry"})
                continue
            name = entry.get("name")
            size = entry.get("size")
            sha = entry.get("sha256")
            if not isinstance(name, str):
                results.append({"result": "reject", "reason": "Invalid file name"})
                continue
            if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
                results.append({"result": "reject", "reason": "Invalid file size"})
                continue
            if (
                not isinstance(sha, str)
                or len(sha) != 64
                or any(ch not in HEX_DIGITS for ch in sha.lower())
            ):
                results.append({"result": "reject", "reason": "Invalid file checksum"})
                continue
            sha = sha.lower()
            if self.store.known(sha):
                results.append({"result": "known"})
                continue
            if self.policy == "ask":
                if self.decider is None or not self.decider(entry):
                    results.append({"result": "reject", "reason": "Approval required"})
                    continue
            upload, reason = self.store.create(name, size, sha)
            if upload is None:
                results.append(
                    {"result": "reject", "reason": reason or "Cannot accept file"}
                )
                continue
            results.append(
                {
                    "result": "accept",
                    "upload": {"url": f"files/{upload.id}", "token": self.token},
                }
            )
        links = payload.get("links")
        if not isinstance(links, list):
            links = []
        link_results = [
            {"result": "reject", "reason": "Link drops are not supported"}
            for _ in links
        ]
        return {"files": results, "links": link_results}


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, endpoint: FileDropEndpoint):
        super().__init__(address, handler)
        self.endpoint = endpoint


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30
    max_offers_bytes = 1024 * 1024
    max_offers_files = 1000

    @property
    def endpoint(self) -> FileDropEndpoint:
        return self.server.endpoint  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:
        log.debug("%s - %s", self.address_string(), fmt % args)

    def _authorized(self) -> bool:
        return self.headers.get("Authorization", "") == f"Bearer {self.endpoint.token}"

    def _content_length(self, max_size: int) -> int | None:
        raw = self.headers.get("Content-Length")
        if raw is None:
            self.close_connection = True
            self._send_json(411, {"error": "length required"})
            return None
        try:
            length = int(raw)
        except ValueError:
            self.close_connection = True
            self._send_json(400, {"error": "invalid content-length"})
            return None
        if length < 0:
            self.close_connection = True
            self._send_json(400, {"error": "invalid content-length"})
            return None
        if length > max_size:
            self.close_connection = True
            self._send_json(413, {"error": "payload too large"})
            return None
        return length

    def _read_exact(self, length: int) -> bytes | None:
        try:
            data = self.rfile.read(length)
        except OSError:
            self.close_connection = True
            return None
        if len(data) != length:
            self.close_connection = True
            self._send_json(400, {"error": "truncated body"})
            return None
        return data

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_tus(self, code: int, offset: int) -> None:
        self.send_response(code)
        self.send_header("Tus-Resumable", "1.0.0")
        self.send_header("Upload-Offset", str(offset))
        if code != 204:
            self.send_header("Content-Length", "0")
        self.end_headers()

    def _upload_id(self) -> str | None:
        prefix = "/files/"
        if not self.path.startswith(prefix):
            return None
        upload_id = self.path[len(prefix) :].split("?", 1)[0]
        return upload_id or None

    def do_POST(self) -> None:
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        if self.path.rstrip("/") != "/offers":
            self._send_json(404, {"error": "not found"})
            return
        length = self._content_length(self.max_offers_bytes)
        if length is None:
            return
        if length == 0:
            self.close_connection = True
            self._send_json(400, {"error": "empty body"})
            return
        data = self._read_exact(length)
        if data is None:
            return
        try:
            payload = json.loads(data)
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"error": "invalid json"})
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "invalid json"})
            return
        files = payload.get("files")
        if files is None:
            files = []
        if not isinstance(files, list):
            self._send_json(400, {"error": "invalid files"})
            return
        if len(files) > self.max_offers_files:
            self._send_json(413, {"error": "too many files"})
            return
        links = payload.get("links")
        if links is None:
            links = []
        if not isinstance(links, list):
            self._send_json(400, {"error": "invalid links"})
            return
        try:
            result = self.endpoint.handle_offers(payload)
        except Exception:
            log.exception("file-drop offer failed")
            self._send_json(500, {"error": "internal error"})
            return
        self._send_json(200, result)

    def do_HEAD(self) -> None:
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        upload_id = self._upload_id()
        upload = self.endpoint.store.head(upload_id) if upload_id else None
        if upload is None:
            self._send_json(404, {"error": "not found"})
            return
        self.send_response(200)
        self.send_header("Tus-Resumable", "1.0.0")
        self.send_header("Upload-Offset", str(upload.offset))
        self.send_header("Upload-Length", str(upload.size))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_PATCH(self) -> None:
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        if self.headers.get("Tus-Resumable") != "1.0.0":
            self._send_json(400, {"error": "Tus-Resumable: 1.0.0 required"})
            return
        upload_id = self._upload_id()
        if upload_id is None:
            self._send_json(404, {"error": "not found"})
            return
        length = self._content_length(self.endpoint.store.max_file)
        if length is None:
            return
        data = self._read_exact(length)
        if data is None:
            return
        upload, offset, error = self.endpoint.store.append(upload_id, data)
        if error == "hash":
            self._send_tus(460, offset)
            return
        if error == "overflow":
            self._send_tus(409, offset)
            return
        if error == "unknown":
            self._send_tus(404, offset)
            return
        if error == "io":
            log.exception("file-drop storage error")
            self._send_json(500, {"error": "storage error"})
            return
        if upload is None:
            self._send_tus(404, offset)
            return
        if upload.completed and upload.saved_path:
            self.endpoint.received.append(
                {
                    "name": upload.saved_path,
                    "size": upload.size,
                    "sha256": upload.sha256,
                    "path": str(self.endpoint.target_dir / upload.saved_path),
                }
            )
        self._send_tus(204, offset)

    def do_GET(self) -> None:
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        if self.path.rstrip("/") != "/events":
            self._send_json(404, {"error": "not found"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            while True:
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
                time.sleep(15)
        except (OSError, ConnectionError):
            return


class FileDropController:
    """Owns a FileDropEndpoint lifecycle for the UI and headless runtime."""

    def __init__(self, ask_decider=None):
        self._ask = ask_decider
        self._endpoint: FileDropEndpoint | None = None
        self.last_error: str | None = None

    @property
    def running(self) -> bool:
        return self._endpoint is not None and self._endpoint.is_running()

    @property
    def port(self) -> int:
        return self._endpoint.port if self._endpoint is not None else 0

    @property
    def received(self) -> list[dict]:
        return list(self._endpoint.received) if self._endpoint is not None else []

    def start(self, cfg: dict) -> bool:
        if self.running:
            return True
        endpoint = FileDropEndpoint(cfg, decider=self._ask)
        try:
            endpoint.start()
        except OSError as exc:
            self.last_error = str(exc)
            return False
        self._endpoint = endpoint
        self.last_error = None
        return True

    def stop(self) -> None:
        if self._endpoint is not None:
            self._endpoint.stop()
        self._endpoint = None
        self.last_error = None