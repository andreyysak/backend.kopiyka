import re
from pathlib import Path

import pytest

from app.core.exceptions import NotFoundError, ValidationError
from app.receipts.storage import LocalStorage


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path / "files")


async def test_save_open_delete(storage: LocalStorage) -> None:
    key = await storage.save(b"receipt", ext="jpg")

    assert re.fullmatch(r"receipts/\d{4}/\d{2}/[0-9a-f]{32}\.jpg", key)
    assert await storage.open(key) == b"receipt"
    assert [path.name for path in storage.root.rglob("*") if path.is_file()] == [Path(key).name]

    await storage.delete(key)
    await storage.delete(key)  # already gone
    with pytest.raises(NotFoundError):
        await storage.open(key)


@pytest.mark.parametrize(
    "key", ["../outside.txt", "receipts/../../outside.txt", "/etc/hosts", "", "."]
)
async def test_keys_cannot_leave_the_root(storage: LocalStorage, key: str) -> None:
    outside = storage.root.parent / "outside.txt"
    outside.write_bytes(b"secret")

    for operation in (storage.open, storage.delete):
        with pytest.raises(ValidationError):
            await operation(key)
    assert outside.read_bytes() == b"secret"


async def test_symlink_cannot_leave_the_root(storage: LocalStorage) -> None:
    storage.root.mkdir(parents=True)
    (storage.root / "link").symlink_to(storage.root.parent)

    with pytest.raises(ValidationError):
        await storage.open("link/anything")


@pytest.mark.parametrize("ext", ["", "../x", "jpg/..", "JPG", "a" * 9])
async def test_bad_extension(storage: LocalStorage, ext: str) -> None:
    with pytest.raises(ValidationError):
        await storage.save(b"x", ext=ext)
