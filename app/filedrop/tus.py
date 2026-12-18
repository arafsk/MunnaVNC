"""Minimal tus 1.0.0 upload store (core protocol, no creation extension).

The receiver pre-creates an upload when it accepts an offer; clients resume
with HEAD (offset) and PATCH (bytes from the offset). Files are verified
against the offered SHA-256 and only then moved into the target folder.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Upload:
    id: str
    name: str
    size: int
    sha256: str
    temp_path: Path
    offset: int = 0
    digest: Any = field(default_factory=hashlib.sha256)
    completed: bool = False
    saved_path: str | None = None


class TusUploadStore:
    def __init__(self, target_dir: str | Path, max_file: int, max_total: int):
        self.target_dir = Path(target_dir)
        self.tmp_dir = self.target_dir / ".filedrop-tmp"
        self.index_path = self.target_dir / ".filedrop-index.json"
        self.max_file = int(max_file)
        self.max_total = int(max_total)
        self.total_bytes = 0
        self._uploads: dict[str, Upload] = {}
        self._index: dict[str, str] = {}
        self._load_index()

    def _load_index(self) -> None:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._index = {str(k): str(v) for k, v in data.items() if v}
        except (OSError, json.JSONDecodeError):
            self._index = {}

    def _save_index(self) -> None:
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, self.index_path)

    def known(self, sha256: str) -> bool:
        return sha256 in self._index

    def _writable_target(self) -> bool:
        return self.target_dir.is_dir() and os.access(self.target_dir, os.W_OK)

    def _ensure_tmp(self) -> bool:
        try:
            self.tmp_dir.mkdir(parents=True, exist_ok=True)
            return True
        except OSError:
            return False

    def create(
        self, name: str, size: int, sha256: str
    ) -> tuple[Upload | None, str | None]:
        safe = Path(name).name
        if safe != name or name in ("", ".", ".."):
            return None, "Invalid file name"
        if size <= 0:
            return None, "Empty files are not supported"
        if size > self.max_file:
            return None, "File exceeds the maximum size"
        if self.known(sha256):
            return None, "known"
        if not self._writable_target() or not self._ensure_tmp():
            return None, "Target directory is not writable"
        if self.total_bytes + size > self.max_total:
            return None, "Total upload limit reached"
        upload_id = uuid.uuid4().hex
        temp_path = self.tmp_dir / upload_id
        temp_path.write_bytes(b"")
        upload = Upload(
            id=upload_id, name=safe, size=size, sha256=sha256, temp_path=temp_path
        )
        self._uploads[upload_id] = upload
        return upload, None

    def head(self, upload_id: str) -> Upload | None:
        return self._uploads.get(upload_id)

    def append(
        self, upload_id: str, data: bytes
    ) -> tuple[Upload | None, int, str | None]:
        upload = self._uploads.get(upload_id)
        if upload is None:
            return None, 0, "unknown"
        if upload.completed:
            return upload, upload.offset, "completed"
        remaining = upload.size - upload.offset
        if len(data) > remaining:
            return None, upload.offset, "overflow"
        with open(upload.temp_path, "r+b") as fh:
            fh.seek(upload.offset)
            fh.write(data)
            upload.digest.update(data)
            upload.offset += len(data)
        if upload.offset < upload.size:
            return upload, upload.offset, None
        if upload.digest.hexdigest() != upload.sha256:
            upload.temp_path.unlink(missing_ok=True)
            self._uploads.pop(upload_id, None)
            return None, upload.offset, "hash"
        final = self._unique_path(upload.name)
        os.replace(upload.temp_path, final)
        self._index[upload.sha256] = final.name
        self._save_index()
        self.total_bytes += upload.size
        upload.saved_path = final.name
        upload.completed = True
        self._uploads.pop(upload_id, None)
        return upload, upload.offset, None

    def _unique_path(self, name: str) -> Path:
        candidate = self.target_dir / name
        if not candidate.exists():
            return candidate
        stem, suffix = candidate.stem, candidate.suffix
        for i in range(1, 1000):
            candidate = self.target_dir / f"{stem} ({i}){suffix}"
            if not candidate.exists():
                return candidate
        raise RuntimeError("too many file name collisions")

    def abort(self, upload_id: str) -> None:
        upload = self._uploads.pop(upload_id, None)
        if upload is not None:
            upload.temp_path.unlink(missing_ok=True)

    def abort_all(self) -> None:
        for upload in list(self._uploads.values()):
            upload.temp_path.unlink(missing_ok=True)
        self._uploads.clear()