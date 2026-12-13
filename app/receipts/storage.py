"""Where receipt files live. Local disk now; S3 can implement the same protocol later."""

import asyncio
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from app.core.exceptions import NotFoundError, ValidationError

_EXTENSION = re.compile(r"[a-z0-9]{1,8}")


class Storage(Protocol):
    async def save(self, data: bytes, *, ext: str) -> str:
        """Store a new file and return its storage key."""
        ...

    async def open(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    async def save(self, data: bytes, *, ext: str) -> str:
        if not _EXTENSION.fullmatch(ext):
            raise ValidationError("Некоректне розширення файлу", code="invalid_extension")
        now = datetime.now(UTC)
        key = f"receipts/{now:%Y}/{now:%m}/{uuid.uuid4().hex}.{ext}"
        await asyncio.to_thread(self._write, self._path(key), data)
        return key

    async def open(self, key: str) -> bytes:
        try:
            return await asyncio.to_thread(self._path(key).read_bytes)
        except FileNotFoundError as exc:
            raise NotFoundError("Файл не знайдено", code="file_not_found") from exc

    async def delete(self, key: str) -> None:
        """Deleting a file that is already gone is fine."""
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)

    def _path(self, key: str) -> Path:
        # resolve() collapses ".." and symlinks; an absolute key would replace the root
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValidationError("Некоректний ключ файлу", code="invalid_storage_key")
        return path

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Rename at the end, so that a half-written file is never visible under its key
        partial = path.with_name(f"{path.name}.part")
        partial.write_bytes(data)
        partial.replace(path)
