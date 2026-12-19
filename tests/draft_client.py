"""Minimal VNC File Drop draft client (test helper).

Just enough RFB to declare the DesktopEndpoint pseudo-encoding, read the
server's announcement, and move files with offers + tus uploads. Not shipped;
used by the integration tests.
"""

from __future__ import annotations

import hashlib
import json
import socket
import ssl
import struct
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

DESKTOP_ENDPOINT_ENCODING = 0x46445031
SERVICE_NAME = "file-drop"


def build_rect(
    url: str,
    token: str,
    flags: int = 0,
    service: str = SERVICE_NAME,
    version: int = 1,
) -> bytes:
    """Build the DesktopEndpoint pseudo-encoding payload (Appendix A layout)."""
    url_b = url.encode("utf-8")
    token_b = token.encode("utf-8")
    service_b = service.encode("ascii")
    return b"".join(
        [
            bytes([version, flags]),
            struct.pack(">H", 0),
            struct.pack(">H", len(service_b)),
            service_b,
            struct.pack(">H", len(url_b)),
            url_b,
            struct.pack(">H", len(token_b)),
            token_b,
        ]
    )


def entry_for_path(path: str | Path) -> dict[str, Any]:
    """Build a draft offer entry for a local file (SHA-256 computed here)."""
    path = Path(path)
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "name": path.name,
        "size": path.stat().st_size,
        "sha256": digest.hexdigest(),
        "type": "application/octet-stream",
    }


class DraftClient:
    def __init__(
        self,
        host: str,
        port: int,
        ssl_context: ssl.SSLContext | None = None,
        http_context: ssl.SSLContext | None = None,
        timeout: float = 10,
        password: str | None = None,
    ):
        self.host = host
        self.port = port
        self.ssl_context = ssl_context
        self.http_context = http_context or ssl._create_unverified_context()
        self.timeout = timeout
        self.password = password
        self.sock: socket.socket | None = None
        self.files = None
        self.pixel_format_bpp = 32
        self.endpoint_url = ""
        self.token = ""
        self.flags = 0

    def connect(self, declare_endpoint: bool = True) -> None:
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        if self.ssl_context is not None:
            sock = self.ssl_context.wrap_socket(sock, server_hostname=self.host)
        self.sock = sock
        self.files = sock.makefile("rb")
        self._sendall(b"RFB 003.008\n")
        version = self._read_exact(12)
        if version == b"RFB 003.008\n":
            pass
        elif version == b"RFB 003.003\n":
            self._sendall(b"RFB 003.003\n")
        else:
            raise RuntimeError(f"unsupported RFB version: {version!r}")
        ntypes = self._read_u8()
        types = [self._read_u8() for _ in range(ntypes)]
        if self.password is not None and 19 in types:
            self._authenticate_vencrypt(types)
        elif 1 in types:
            self._sendall(b"\x01")
            if self._read_u32() != 0:
                raise RuntimeError("security authentication failed")
        else:
            raise RuntimeError(f"no usable security type; got {types}")
        self._sendall(b"\x01")  # ClientInit: shared
        self._read_server_init()
        if declare_endpoint:
            self.set_encoding(DESKTOP_ENDPOINT_ENCODING)
        else:
            self.set_encoding(0)  # raw only: no endpoint announcement

    def _authenticate_vencrypt(self, types: list[int]) -> None:
        self._sendall(b"\x13")  # VeNCrypt
        version = self._read_u16()
        if version not in (2, 3):
            raise RuntimeError(f"unsupported VeNCrypt version: {version}")
        count = self._read_u8()
        subtypes = [self._read_u16() for _ in range(count)]
        tls_vnc = 0x0102
        if tls_vnc not in subtypes:
            raise RuntimeError(f"no TLSVnc subtype; got {subtypes}")
        self._sendall(struct.pack(">H", tls_vnc))
        context = self.ssl_context or ssl._create_unverified_context()
        self.sock = context.wrap_socket(self.sock, server_hostname=self.host)
        self.files = self.sock.makefile("rb")
        password = self.password.encode("utf-8")[:8].ljust(8, b"\x00")
        self._sendall(password)
        if self._read_u32() != 0:
            raise RuntimeError("VNC authentication failed")

    def close(self) -> None:
        for stream in (self.files, self.sock):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass

    def set_encoding(self, encoding: int) -> None:
        self._sendall(
            bytes([2, 0])
            + struct.pack(">H", 1)
            + struct.pack(">I", encoding)
            + struct.pack(">I", 0)
        )

    def read_endpoint(self, timeout: float | None = None) -> tuple[str, str, int] | None:
        """Read the announcement, or return None if it does not arrive."""
        old_timeout = None
        if timeout is not None and self.sock is not None:
            old_timeout = self.sock.gettimeout()
            self.sock.settimeout(timeout)
        try:
            while True:
                msg_type = self._read_u8()
                if msg_type == 0:  # FramebufferUpdate
                    self._read_u8()  # pad
                    rects = self._read_u16()
                    for _ in range(rects):
                        _x = self._read_u16()
                        _y = self._read_u16()
                        width = self._read_u16()
                        height = self._read_u16()
                        encoding = self._read_u32()
                        if encoding == DESKTOP_ENDPOINT_ENCODING:
                            return self._parse_endpoint_rect()
                        if encoding == 0:  # raw
                            self._skip(width * height * (self.pixel_format_bpp // 8))
                        else:
                            raise RuntimeError(
                                f"unsupported rect encoding: {encoding:#x}"
                            )
                elif msg_type == 1:  # SetColourMapEntries
                    self._read_u8()  # pad
                    count = self._read_u16()
                    self._skip(6 * count)
                elif msg_type == 2:  # Bell
                    continue
                elif msg_type == 3:  # ServerCutText
                    self._skip(self._read_u32())
                else:
                    raise RuntimeError(f"unexpected server message: {msg_type}")
        except socket.timeout:
            return None
        finally:
            if old_timeout is not None and self.sock is not None:
                self.sock.settimeout(old_timeout)

    def send_offers(self, entries: list[dict], links: list[dict] | None = None) -> dict:
        body = {"files": list(entries), "links": list(links or [])}
        request = urllib.request.Request(
            self._join("offers"), data=json.dumps(body).encode(), method="POST"
        )
        request.add_header("Content-Type", "application/json")
        request.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(request, context=self.http_context, timeout=10) as response:
            return json.loads(response.read())

    def upload_tus(
        self,
        path: str | Path,
        upload_url: str,
        token: str | None = None,
        chunk_size: int = 65536,
    ) -> int:
        token = token or self.token
        url = self._join(upload_url)
        size = Path(path).stat().st_size
        offset = self._tus_head(url, token)
        with open(path, "rb") as fh:
            while offset < size:
                fh.seek(offset)
                chunk = fh.read(chunk_size)
                if not chunk:
                    break
                status = self._tus_patch(url, token, chunk)
                if status not in (200, 204):
                    raise RuntimeError(f"tus PATCH failed with {status}")
                offset += len(chunk)
        return offset

    def _join(self, path: str) -> str:
        return urljoin(self.endpoint_url, path)

    def _tus_head(self, url: str, token: str) -> int:
        request = urllib.request.Request(url, method="HEAD")
        request.add_header("Authorization", f"Bearer {token}")
        request.add_header("Tus-Resumable", "1.0.0")
        with urllib.request.urlopen(request, context=self.http_context, timeout=10) as response:
            return int(response.headers.get("Upload-Offset", "0"))

    def _tus_patch(self, url: str, token: str, chunk: bytes) -> int:
        request = urllib.request.Request(url, data=chunk, method="PATCH")
        request.add_header("Authorization", f"Bearer {token}")
        request.add_header("Tus-Resumable", "1.0.0")
        request.add_header("Content-Type", "application/offset+octet-stream")
        try:
            with urllib.request.urlopen(request, context=self.http_context, timeout=30) as response:
                return response.status
        except urllib.error.HTTPError as exc:
            return exc.code

    def _parse_endpoint_rect(self) -> tuple[str, str, int]:
        version = self._read_u8()
        flags = self._read_u8()
        self._read_u16()  # reserved
        service_length = self._read_u16()
        service = self._read_exact(service_length).decode("ascii")
        if service != SERVICE_NAME:
            raise RuntimeError(f"unexpected service: {service!r}")
        url_length = self._read_u16()
        url = self._read_exact(url_length).decode("utf-8")
        token_length = self._read_u16()
        token = self._read_exact(token_length).decode("utf-8")
        self.endpoint_url, self.token, self.flags = url, token, flags
        return url, token, flags

    def _read_server_init(self) -> None:
        self._read_u16()  # width
        self._read_u16()  # height
        pixel_format = self._read_exact(16)
        self.pixel_format_bpp = pixel_format[0]
        name_length = self._read_u32()
        self._read_exact(name_length)  # desktop name

    def _sendall(self, data: bytes) -> None:
        assert self.sock is not None
        self.sock.sendall(data)

    def _read_exact(self, count: int) -> bytes:
        assert self.files is not None
        data = self.files.read(count)
        if len(data) != count:
            raise RuntimeError("short read from RFB server")
        return data

    def _read_u8(self) -> int:
        return self._read_exact(1)[0]

    def _read_u16(self) -> int:
        return struct.unpack(">H", self._read_exact(2))[0]

    def _read_u32(self) -> int:
        return struct.unpack(">I", self._read_exact(4))[0]

    def _skip(self, count: int) -> None:
        assert self.files is not None
        remaining = count
        while remaining > 0:
            chunk = self.files.read(min(remaining, 65536))
            if not chunk:
                raise RuntimeError("short skip from RFB server")
            remaining -= len(chunk)


class FakeDraftServer:
    """Minimal RFB server that announces a DesktopEndpoint rectangle."""

    def __init__(
        self,
        endpoint_url: str,
        token: str,
        flags: int = 0,
        password: str | None = None,
        cert_path: str | None = None,
        key_path: str | None = None,
    ):
        self.endpoint_url = endpoint_url
        self.password = password
        self.cert_path = cert_path
        self.key_path = key_path
        self.payload = build_rect(endpoint_url, token, flags=flags)
        self.seen_encodings: list[int] = []
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(1)
        self.port = self._socket.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> "FakeDraftServer":
        self._thread.start()
        return self

    def _serve(self) -> None:
        conn, _ = self._socket.accept()
        try:
            self._handle(conn)
        except OSError:
            pass
        except Exception as exc:  # noqa: BLE001 - surface fake-server bugs in tests
            print(f"FAKE SERVER ERROR: {exc!r}", flush=True)
        finally:
            conn.close()

    def _handle(self, conn) -> None:
        files = conn.makefile("rb")
        files.read(12)  # client version
        conn.sendall(b"RFB 003.008\n")
        if self.password is not None:
            conn.sendall(bytes([1, 19]))  # VeNCrypt only
            if files.read(1) != b"\x13":
                raise RuntimeError("client did not choose VeNCrypt")
            conn.sendall(
                struct.pack(">H", 3) + bytes([1]) + struct.pack(">H", 0x0102)
            )
            if files.read(2) != struct.pack(">H", 0x0102):
                raise RuntimeError("client did not choose TLSVnc")
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.cert_path, self.key_path)
            conn = context.wrap_socket(conn, server_side=True)
            files = conn.makefile("rb")
            if files.read(8) != self.password.encode("utf-8")[:8].ljust(8, b"\x00"):
                conn.sendall(struct.pack(">I", 1))
                return
            conn.sendall(struct.pack(">I", 0))  # security result
        else:
            conn.sendall(bytes([1, 1]))  # one security type: None
            if files.read(1) != b"\x01":
                raise RuntimeError("client did not choose None security")
            conn.sendall(struct.pack(">I", 0))  # security result
        files.read(1)  # ClientInit (shared)
        pixel_format = (
            bytes([32, 24, 0, 1])
            + struct.pack(">HHH", 255, 255, 255)
            + bytes([16, 8, 0])
            + b"\x00\x00\x00"
        )
        name = b"fake"
        conn.sendall(
            struct.pack(">HH", 640, 480)
            + pixel_format
            + struct.pack(">I", len(name))
            + name
        )
        while True:
            message_type = files.read(1)[0]
            if message_type == 2:  # SetEncodings
                files.read(1)  # pad
                count = struct.unpack(">H", files.read(2))[0]
                for _ in range(count):
                    encoding = struct.unpack(">I", files.read(4))[0]
                    length = struct.unpack(">I", files.read(4))[0]
                    self.seen_encodings.append(encoding)
                    files.read(length)
                break
            raise RuntimeError(f"unexpected client message: {message_type}")
        rect = (
            struct.pack(">HHHH", 0, 0, 0, 0)
            + struct.pack(">I", DESKTOP_ENDPOINT_ENCODING)
            + self.payload
        )
        conn.sendall(bytes([0, 0]) + struct.pack(">H", 1) + rect)