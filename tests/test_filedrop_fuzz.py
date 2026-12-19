"""Fuzz/robustness tests for the file-drop offer/TUS endpoint and store.

The HTTP fuzz is deterministic and bounded; it asserts malformed input never
causes a 5xx/hang, unsafe names are rejected, pending uploads respect max_total,
completed files are hashed correctly and mode 0600, and temporary files do not
survive stop/abort.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import socket
import ssl
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from app.filedrop import cert
from app.filedrop.endpoint import FileDropEndpoint
from app.filedrop.tus import TusUploadStore

SEED = 0xF00D
ITERATIONS = int(os.environ.get("FILEDROP_FUZZ_ITERATIONS", "100"))
MAX_FILE = 4096
MAX_TOTAL = 8192
TOKEN = "fuzz-token"

TRICKY_NAMES = [
    "../evil.txt",
    "/abs/evil.txt",
    "..\\evil.txt",
    "a/b.txt",
    "a\\b.txt",
    "a\x00b.txt",
    "line\nbreak.txt",
    "ctrl\x1fb.txt",
    ".",
    "..",
    "",
    "x" * 300 + ".txt",
    "normal.txt",
    "unicode-\u00e9\u4e2d.txt",
]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _unsafe_name(name: object) -> bool:
    if not isinstance(name, str) or name in ("", ".", ".."):
        return True
    if "/" in name or "\\" in name:
        return True
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return True
    return len(name.encode("utf-8")) > 255


UNSAFE_NAMES = [name for name in TRICKY_NAMES if _unsafe_name(name)]


class FuzzEndpointTests(unittest.TestCase):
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
        self._endpoints: list[FileDropEndpoint] = []

    def tearDown(self) -> None:
        for endpoint in reversed(self._endpoints):
            endpoint.stop()
        self._tmp.cleanup()

    def _start(self, inbox: Path | None = None, **overrides) -> FileDropEndpoint:
        cfg = {
            "port": 0,
            "bind_host": "127.0.0.1",
            "target_dir": str(inbox or self.inbox),
            "policy": "auto",
            "token": TOKEN,
            "cert_path": str(self.cert),
            "key_path": str(self.key),
            "max_file": MAX_FILE,
            "max_total": MAX_TOTAL,
        }
        cfg.update(overrides)
        endpoint = FileDropEndpoint(cfg)
        endpoint.start()
        self._endpoints.append(endpoint)
        return endpoint

    def _request(self, endpoint, method, path, body=None, token=TOKEN, headers=None):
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

    def _patch(self, endpoint, url, data: bytes, headers=None):
        extra = {
            "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream",
        }
        extra.update(headers or {})
        return self._request(endpoint, "PATCH", url, body=data, headers=extra)

    def _offer(self, endpoint, name: str, content: bytes):
        body = {
            "files": [
                {
                    "name": name,
                    "size": len(content),
                    "sha256": _sha(content),
                    "type": "application/octet-stream",
                }
            ]
        }
        return self._request(endpoint, "POST", "/offers", body)

    def _raw_status(self, endpoint, request: bytes, timeout: float = 4.0):
        with socket.create_connection(("127.0.0.1", endpoint.port), timeout=timeout) as raw:
            with self.ctx.wrap_socket(raw, server_hostname="localhost") as sock:
                sock.sendall(request)
                sock.settimeout(timeout)
                data = b""
                try:
                    while b"\r\n\r\n" not in data:
                        chunk = sock.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                except (socket.timeout, ssl.SSLError, OSError):
                    pass
        if not data:
            return None
        try:
            return int(data.split(b" ", 2)[1])
        except (IndexError, ValueError):
            return None

    def _raw(self, method: str, path: str, body: bytes = b"", headers=None, length=None) -> bytes:
        headers = dict(headers or {})
        headers.setdefault("Host", "localhost")
        headers.setdefault("Authorization", f"Bearer {TOKEN}")
        if length is not None:
            headers["Content-Length"] = str(length)
        elif body:
            headers["Content-Length"] = str(len(body))
        lines = [f"{method} {path} HTTP/1.1", f"Host: localhost"]
        lines += [f"{k}: {v}" for k, v in headers.items()]
        return ("\r\n".join(lines) + "\r\n\r\n").encode() + body

    def _assert_fs(self, endpoint: FileDropEndpoint) -> None:
        received = {Path(entry["path"]).name: entry["sha256"] for entry in endpoint.received}
        for path in self.inbox.iterdir():
            if path.name.startswith(".filedrop"):
                continue
            self.assertTrue(path.is_file(), f"unexpected non-file in inbox: {path}")
            self.assertEqual(
                _sha(path.read_bytes()),
                received.get(path.name),
                f"unexpected or corrupt inbox file: {path.name}",
            )
        for bad in (self.tmp / "evil.txt", self.tmp.parent / "evil.txt"):
            self.assertFalse(bad.exists(), f"path traversal wrote outside inbox: {bad}")

    def test_fuzz_offers_and_uploads(self) -> None:
        endpoint = self._start()
        rng = random.Random(SEED)
        for index in range(ITERATIONS):
            mode = rng.random()
            if mode < 0.55:
                content = os.urandom(rng.randrange(0, 400)) if rng.random() < 0.85 else b"0123456789"
                name = (
                    rng.choice(TRICKY_NAMES + ["ok.txt", "data.bin", "unicode-\u00e9.txt"])
                    if rng.random() < 0.7
                    else "".join(rng.choice("ab./\\\n\x00 ") for _ in range(rng.randrange(0, 24)))
                )
                size = len(content) if rng.random() > 0.2 else rng.choice(
                    [0, -1, 10**9, "3", True, 3.5, None, [1], {}]
                )
                sha = _sha(content) if rng.random() > 0.2 else rng.choice(
                    ["", "z" * 64, _sha(content).upper(), None, 123, "abc"]
                )
                entry = {"name": name, "size": size, "sha256": sha}
                if rng.random() < 0.15:
                    entry["extra"] = {"x": rng.random()}
                files = [entry]
                if rng.random() < 0.10:
                    files = rng.choice(["nope", {"a": 1}, None, [1, 2], [entry, "bad"]])
                payload = {
                    "files": files,
                    "links": [] if rng.random() > 0.1 else rng.choice(["x", {"a": 1}, None]),
                }
                if rng.random() < 0.04:
                    payload = rng.choice([[1], "x", 1, None, []])
                status, _, body = self._request(endpoint, "POST", "/offers", payload)
                self.assertNotEqual(status, 500, msg=f"iter {index}: 500 for {payload!r}")
                self.assertIn(status, (200, 400, 413), msg=f"iter {index}: {status} for {payload!r}")
                if status == 200:
                    try:
                        data = json.loads(body)
                    except Exception as exc:
                        self.fail(f"iter {index}: invalid JSON response {body!r}: {exc}")
                    results = data.get("files") if isinstance(data, dict) else []
                    if isinstance(files, list) and len(results) == len(files):
                        for entry, result in zip(files, results):
                            if not isinstance(entry, dict) or result.get("result") != "accept":
                                continue
                            name = entry.get("name")
                            size = entry.get("size")
                            sha = entry.get("sha256")
                            self.assertFalse(_unsafe_name(name), msg=f"iter {index}: accepted unsafe name {name!r}")
                            self.assertIsInstance(size, int)
                            self.assertNotIsInstance(size, bool)
                            self.assertTrue(0 < size <= MAX_FILE, msg=f"iter {index}: accepted size {size!r}")
                            self.assertIsInstance(sha, str)
                            self.assertEqual(len(sha), 64)
                            self.assertTrue(all(ch in "0123456789abcdef" for ch in sha.lower()))
                            patch_status, _, _ = self._patch(endpoint, result["upload"]["url"], os.urandom(size))
                            self.assertIn(patch_status, (204, 460), msg=f"iter {index}: patch {patch_status}")
                            if patch_status == 204:
                                self._assert_fs(endpoint)
            elif mode < 0.80:
                name = rng.choice(["ok.txt", "data.bin", "collision.txt", "ubn\u00e9.txt"])
                content = os.urandom(rng.randrange(1, 1000))
                status, _, body = self._offer(endpoint, name, content)
                self.assertEqual(status, 200)
                result = json.loads(body)["files"][0]
                if result["result"] == "accept":
                    url = result["upload"]["url"]
                    choice = rng.random()
                    if choice < 0.5:
                        self.assertEqual(self._patch(endpoint, url, content)[0], 204)
                    elif choice < 0.75:
                        cut = rng.randrange(1, len(content))
                        self.assertEqual(self._patch(endpoint, url, content[:cut])[0], 204)
                        self.assertEqual(self._patch(endpoint, url, content[cut:])[0], 204)
                    else:
                        self.assertEqual(self._patch(endpoint, url, os.urandom(len(content)))[0], 460)
            else:
                # Wrong auth/method/path cases must not 5xx.
                self.assertEqual(self._request(endpoint, "POST", "/offers", {"files": []}, token="wrong")[0], 401)
                probe = json.loads(self._offer(endpoint, "probe.bin", b"probe")[2])["files"][0]
                if probe["result"] == "accept":
                    self.assertEqual(
                        self._patch(
                            endpoint,
                            probe["upload"]["url"],
                            b"probe",
                            headers={"Tus-Resumable": "2.0.0"},
                        )[0],
                        400,
                    )
                    self.assertEqual(self._patch(endpoint, probe["upload"]["url"], b"probe")[0], 204)
                self.assertEqual(
                    self._request(endpoint, "PATCH", "/files/does-not-exist", b"x", headers={"Tus-Resumable": "1.0.0"})[0],
                    404,
                )
                self.assertEqual(
                    self._request(endpoint, "PATCH", "/files/../../etc/passwd", b"x", headers={"Tus-Resumable": "1.0.0"})[0],
                    404,
                )
                self.assertIn(
                    self._request(endpoint, "PUT", "/offers", b"{}")[0],
                    (405, 501),
                )
            if index % 20 == 19:
                self._assert_fs(endpoint)
        self._assert_fs(endpoint)
        # The endpoint must still serve valid traffic after the fuzz campaign.
        content = b"still-alive"
        result = json.loads(self._offer(endpoint, "alive.txt", content)[2])["files"][0]
        self.assertEqual(result["result"], "accept")
        self.assertEqual(self._patch(endpoint, result["upload"]["url"], content)[0], 204)
        self._assert_fs(endpoint)
        endpoint.stop()
        self.assertEqual(list((self.inbox / ".filedrop-tmp").iterdir()), [])

    def test_head_offset_and_completed_404(self) -> None:
        endpoint = self._start()
        content = b"0123456789"
        result = json.loads(self._offer(endpoint, "head.bin", content)[2])["files"][0]
        self.assertEqual(result["result"], "accept")
        url = result["upload"]["url"]

        status, headers, _ = self._request(
            endpoint, "HEAD", url, headers={"Tus-Resumable": "1.0.0"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("tus-resumable"), "1.0.0")
        self.assertEqual(headers.get("upload-offset"), "0")
        self.assertEqual(headers.get("upload-length"), str(len(content)))

        self.assertEqual(self._patch(endpoint, url, content[:4])[0], 204)
        status, headers, _ = self._request(
            endpoint, "HEAD", url, headers={"Tus-Resumable": "1.0.0"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("upload-offset"), "4")

        self.assertEqual(self._patch(endpoint, url, content[4:])[0], 204)
        # Completed uploads are removed and answer 404 to both HEAD and PATCH,
        # matching the documented TUS behavior for this endpoint.
        self.assertEqual(
            self._request(endpoint, "HEAD", url, headers={"Tus-Resumable": "1.0.0"})[0],
            404,
        )
        self.assertEqual(self._patch(endpoint, url, b"x")[0], 404)
        self._assert_fs(endpoint)

    def test_offer_count_cap(self) -> None:
        endpoint = self._start(max_file=1024, max_total=10**9)
        files = [
            {"name": f"f{index}.bin", "size": 1, "sha256": _sha(b"x")}
            for index in range(1001)
        ]
        status, _, body = self._request(endpoint, "POST", "/offers", {"files": files})
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body)["error"], "too many files")
        tmp_dir = self.inbox / ".filedrop-tmp"
        self.assertEqual(list(tmp_dir.iterdir()) if tmp_dir.exists() else [], [])

    def test_fuzz_malformed_http(self) -> None:
        endpoint = self._start()
        offer = json.loads(self._offer(endpoint, "patch.bin", b"0123456789")[2])["files"][0]
        self.assertEqual(offer["result"], "accept")
        upload_path = "/" + offer["upload"]["url"]

        base_headers = {
            "Host": "localhost",
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
        }
        cases = [
            (self._raw("POST", "/offers", b"{}", base_headers, length="abc"), 400),
            (self._raw("POST", "/offers", b"{}", base_headers, length="-1"), 400),
            (self._raw("POST", "/offers", b"{}", base_headers, length=100_000_000), 413),
            (self._raw("PATCH", upload_path, b"x", dict(base_headers, **{"Tus-Resumable": "1.0.0"}), length="abc"), 400),
            (self._raw("PATCH", upload_path, b"x", dict(base_headers, **{"Tus-Resumable": "1.0.0"}), length=100_000_000), 413),
            (self._raw("POST", "/offers", b"{}", base_headers, length=0), 400),
        ]
        for request, expected in cases:
            status = self._raw_status(endpoint, request)
            self.assertIsNotNone(status, msg=request[:120])
            self.assertNotEqual(status, 500, msg=request[:120])
            self.assertEqual(status, expected, msg=request[:120])

        malformed_payloads = [
            {"files": "not-a-list"},
            {"files": {"name": "x"}},
            {"files": [None]},
            {"files": ["x"]},
            {"files": [{"name": 5, "size": 1, "sha256": "0" * 64}]},
            {"files": [{"name": "x", "size": "3", "sha256": "0" * 64}]},
            {"files": [{"name": "x", "size": True, "sha256": "0" * 64}]},
            {"files": [{"name": "x", "size": 3.5, "sha256": "0" * 64}]},
            {"files": [{"name": "x", "size": None, "sha256": "0" * 64}]},
            {"files": [{"name": "x", "size": 3, "sha256": None}]},
            {"files": [{"name": "x", "size": 3, "sha256": 123}]},
            {"files": []},
            {"links": "not-a-list"},
            [],
            "not-an-object",
            42,
            None,
        ]
        for payload in malformed_payloads:
            status, _, _ = self._request(endpoint, "POST", "/offers", payload)
            self.assertNotEqual(status, 500, msg=f"payload={payload!r}")
            self.assertIn(status, (200, 400), msg=f"payload={payload!r} -> {status}")

        # Unsupported methods and traversal-ish upload IDs are not 5xx.
        self.assertIn(self._request(endpoint, "PUT", "/offers", b"{}")[0], (405, 501))
        self.assertIn(self._request(endpoint, "DELETE", "/offers", b"{}")[0], (405, 501))
        self.assertEqual(
            self._request(endpoint, "PATCH", "/files/..%2f..%2fetc%2fpasswd", b"x", headers={"Tus-Resumable": "1.0.0"})[0],
            404,
        )
        self._assert_fs(endpoint)
        endpoint.stop()

    def test_filename_and_limit_hardening(self) -> None:
        endpoint = self._start()
        for name in UNSAFE_NAMES:
            status, _, body = self._offer(endpoint, name, b"x")
            self.assertEqual(status, 200, msg=name)
            result = json.loads(body)["files"][0]
            self.assertEqual(result["result"], "reject", msg=f"accepted unsafe name {name!r}")
        self.assertFalse((self.tmp / "evil.txt").exists())
        self.assertFalse((self.tmp.parent / "evil.txt").exists())

        status, _, body = self._offer(endpoint, "ok.txt", b"hello")
        self.assertEqual(status, 200)
        result = json.loads(body)["files"][0]
        self.assertEqual(result["result"], "accept")
        self.assertEqual(self._patch(endpoint, result["upload"]["url"], b"hello")[0], 204)
        final = self.inbox / "ok.txt"
        self.assertTrue(final.is_file())
        self.assertEqual(final.read_bytes(), b"hello")
        self.assertEqual(stat.S_IMODE(final.stat().st_mode), 0o600)
        endpoint.stop()

        # Pending uploads must count against max_total even before completion.
        pending_inbox = self.tmp / "pending"
        pending_inbox.mkdir()
        pending = self._start(pending_inbox, max_file=1024, max_total=300)
        accepted = 0
        rejected = 0
        for index in range(6):
            result = json.loads(
                self._offer(pending, f"p{index}.bin", b"x" * 100)[2]
            )["files"][0]
            if result["result"] == "accept":
                accepted += 1
            else:
                rejected += 1
        self.assertEqual(accepted, 3)
        self.assertEqual(rejected, 3)
        pending.stop()
        self.assertEqual(list((pending_inbox / ".filedrop-tmp").iterdir()), [])

    def test_concurrent_different_uploads(self) -> None:
        endpoint = self._start(max_file=4096, max_total=64 * 1024)
        errors: list[BaseException] = []
        barrier = threading.Barrier(8)

        def worker(index: int) -> None:
            try:
                barrier.wait(timeout=5)
                content = f"file-{index}".encode() * 100
                result = json.loads(self._offer(endpoint, f"concurrent-{index}.txt", content)[2])["files"][0]
                self.assertEqual(result["result"], "accept")
                status, _, _ = self._patch(endpoint, result["upload"]["url"], content)
                self.assertEqual(status, 204)
            except BaseException as exc:  # noqa: BLE001 - surfaced below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse([t for t in threads if t.is_alive()], "concurrent uploads hung")
        self.assertEqual(errors, [])
        self.assertEqual(
            len([p for p in self.inbox.iterdir() if p.is_file() and not p.name.startswith(".filedrop")]),
            8,
        )
        endpoint.stop()


class FuzzStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.inbox = self.tmp / "inbox"
        self.inbox.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _store(self, max_file=2048, max_total=4096):
        return TusUploadStore(self.inbox, max_file, max_total)

    def test_fuzz_store_operations(self) -> None:
        rng = random.Random(SEED + 1)
        store = self._store()
        for _ in range(150):
            name = rng.choice(
                ["ok.txt", "a/b.txt", "../evil.txt", "x" * 300 + ".txt", "", ".", "..", "good.bin", "line\nbreak.txt"]
            )
            data = os.urandom(rng.randrange(1, 300))
            size = len(data) if rng.random() < 0.5 else rng.choice([0, -1, 10**6, 10, 100, "5", True, None])
            upload, reason = store.create(name, size, _sha(data))
            if upload is None:
                self.assertIsNotNone(reason)
                continue
            chunk_size = rng.choice([1, 7, 1000])
            upload_id = upload.id
            offset = 0
            error = None
            while offset < len(data):
                chunk = data[offset:offset + chunk_size]
                upload, offset, error = store.append(upload_id, chunk)
                if error is not None:
                    break
            if (
                upload is not None
                and error is None
                and offset == len(data)
                and upload.completed
            ):
                pass
            else:
                store.abort(upload_id)
        store.abort_all()
        for path in self.inbox.iterdir():
            if path.name.startswith(".filedrop"):
                continue
            self.assertTrue(store.known(_sha(path.read_bytes())), msg=f"unexpected final file {path.name}")
        self.assertEqual(list((self.inbox / ".filedrop-tmp").iterdir()), [])

    def test_symlink_final_name_not_followed(self) -> None:
        store = self._store()
        victim = self.tmp / "victim.txt"
        victim.write_bytes(b"original")
        link = self.inbox / "link.txt"
        link.symlink_to(victim)

        upload, reason = store.create("link.txt", len(b"new"), _sha(b"new"))
        self.assertIsNotNone(upload)
        upload, offset, error = store.append(upload.id, b"new")
        self.assertIsNone(error)
        self.assertTrue(upload.completed)
        # The existing symlink makes the store choose a collision-safe name and
        # must not be followed or overwritten.
        self.assertEqual(victim.read_bytes(), b"original")
        renamed = self.inbox / "link (1).txt"
        self.assertTrue(renamed.is_file())
        self.assertEqual(renamed.read_bytes(), b"new")
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.readlink(), victim)

        # A dangling symlink at the final name is replaced by the regular file,
        # not written through to its (missing) target.
        missing = self.tmp / "missing.txt"
        dangling = self.inbox / "dangling.txt"
        dangling.symlink_to(missing)
        upload, reason = store.create("dangling.txt", len(b"new2"), _sha(b"new2"))
        self.assertIsNotNone(upload)
        upload, offset, error = store.append(upload.id, b"new2")
        self.assertIsNone(error)
        self.assertTrue(upload.completed)
        self.assertFalse(dangling.is_symlink())
        self.assertEqual(dangling.read_bytes(), b"new2")
        self.assertFalse(missing.exists())

    def test_total_recomputed_on_reload(self) -> None:
        store = self._store(max_file=1024, max_total=300)
        for index in range(3):
            content = f"content-{index}".encode().ljust(100, b"-")
            upload, reason = store.create(f"r{index}.bin", len(content), _sha(content))
            self.assertIsNotNone(upload)
            upload, offset, error = store.append(upload.id, content)
            self.assertIsNone(error)
            self.assertTrue(upload.completed)
        self.assertEqual(store.total_bytes, 300)

        # A new store/process must recompute the completed total from the index,
        # otherwise max_total could be bypassed after a restart.
        reloaded = self._store(max_file=1024, max_total=300)
        self.assertEqual(reloaded.total_bytes, 300)
        upload, reason = reloaded.create("overflow.bin", 100, _sha(b"overflow"))
        self.assertIsNone(upload)
        self.assertIsNotNone(reason)
        self.assertIn("limit", reason.lower())

        reloaded_larger = self._store(max_file=1024, max_total=400)
        self.assertEqual(reloaded_larger.total_bytes, 300)
        upload, reason = reloaded_larger.create("fits.bin", 100, _sha(b"fits"))
        self.assertIsNotNone(upload)
        reloaded_larger.abort_all()

    def test_max_total_pending(self) -> None:
        store = self._store(max_file=1024, max_total=300)
        accepted = 0
        for index in range(6):
            upload, reason = store.create(f"p{index}.bin", 100, _sha(f"content-{index}".encode()))
            if upload is not None:
                accepted += 1
            else:
                self.assertIsNotNone(reason)
        self.assertEqual(accepted, 3)
        store.abort_all()

    def test_orphan_cleanup_and_permissions(self) -> None:
        store = self._store()
        tmp_dir = self.inbox / ".filedrop-tmp"
        tmp_dir.mkdir(exist_ok=True)
        (tmp_dir / "orphan").write_bytes(b"orphan")
        # A new store cleans temporary files left by a previous process/crash.
        store = self._store()
        self.assertFalse((tmp_dir / "orphan").exists())

        upload, reason = store.create("perm.bin", 5, _sha(b"hello"))
        self.assertIsNotNone(upload)
        self.assertEqual(stat.S_IMODE(upload.temp_path.stat().st_mode), 0o600)
        upload, offset, error = store.append(upload.id, b"hello")
        self.assertIsNone(error)
        self.assertTrue(upload.completed)
        self.assertEqual(stat.S_IMODE((self.inbox / "perm.bin").stat().st_mode), 0o600)
        self.assertEqual(list(tmp_dir.iterdir()), [])

    def test_concurrent_different_uploads(self) -> None:
        store = self._store(max_file=4096, max_total=64 * 1024)
        errors: list[BaseException] = []
        barrier = threading.Barrier(8)

        def worker(index: int) -> None:
            try:
                barrier.wait(timeout=5)
                content = f"file-{index}".encode() * 100
                upload, reason = store.create(f"concurrent-{index}.txt", len(content), _sha(content))
                self.assertIsNotNone(upload)
                offset = 0
                while offset < len(content):
                    chunk = content[offset:offset + 100]
                    upload, offset, error = store.append(upload.id, chunk)
                    self.assertIsNone(error)
                self.assertTrue(upload.completed)
            except BaseException as exc:  # noqa: BLE001 - surfaced below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse([t for t in threads if t.is_alive()], "concurrent store uploads hung")
        self.assertEqual(errors, [])
        expected = sum(len(f"file-{index}".encode()) * 100 for index in range(8))
        self.assertEqual(store.total_bytes, expected)
        self.assertEqual(len([p for p in self.inbox.iterdir() if p.is_file() and not p.name.startswith(".filedrop")]), 8)
        self.assertEqual(list((self.inbox / ".filedrop-tmp").iterdir()), [])


if __name__ == "__main__":
    unittest.main()