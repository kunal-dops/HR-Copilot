from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol

from backend.core.config import settings


class FileStorage(Protocol):
    def write(self, sha256: str, content: bytes) -> str: ...
    def read(self, storage_key: str) -> bytes: ...
    def delete(self, storage_key: str) -> None: ...
    def exists(self, storage_key: str) -> bool: ...


class LocalFileStorage:
    """Content-addressed storage on the local filesystem.

    Layout: <root>/<sha256[:2]>/<sha256[2:4]>/<sha256>
    """

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path_for(self, sha256: str) -> Path:
        if len(sha256) != 64 or not all(c in "0123456789abcdef" for c in sha256):
            raise ValueError("storage key must be a sha256 hex digest")
        return self.root / sha256[:2] / sha256[2:4] / sha256

    def write(self, sha256: str, content: bytes) -> str:
        target = self._path_for(sha256)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(content)
            tmp.replace(target)
        return sha256

    def read(self, storage_key: str) -> bytes:
        return self._path_for(storage_key).read_bytes()

    def delete(self, storage_key: str) -> None:
        path = self._path_for(storage_key)
        if path.exists():
            path.unlink()

    def exists(self, storage_key: str) -> bool:
        return self._path_for(storage_key).exists()


def hash_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


_storage: LocalFileStorage | None = None


def get_storage() -> LocalFileStorage:
    global _storage
    if _storage is None:
        _storage = LocalFileStorage(settings.DOCUMENTS_STORAGE_PATH)
    return _storage
