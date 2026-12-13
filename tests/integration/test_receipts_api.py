from decimal import Decimal
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.security import create_access_token
from app.db.models import Category, User
from app.receipts.extractors.base import ExtractedItem, ExtractedReceipt
from app.receipts.pipeline import RecognitionPipeline
from app.receipts.storage import LocalStorage
from app.receipts.worker import ReceiptWorker
from tests.images import image_bytes

URL = "/api/v1/receipts"
LIDL = ExtractedReceipt(
    merchant="Lidl",
    total=Decimal("6.35"),
    currency="EUR",
    items=[ExtractedItem(name="Kuracie prsia", total=Decimal("6.35"))],
    confidence=1.0,
    raw_text="private text",
)


class Fake:
    name = "ocr"

    def __init__(self, result: ExtractedReceipt | None) -> None:
        self.result = result

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        return self.result


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(storage_dir=tmp_path, max_upload_mb=1)


@pytest.fixture
def process(sessionmaker: async_sessionmaker[AsyncSession], settings: Settings):
    async def run(result: ExtractedReceipt | None = LIDL) -> None:
        worker = ReceiptWorker(
            sessionmaker, LocalStorage(settings.storage_dir), RecognitionPipeline([Fake(result)])
        )
        while await worker.run_once():
            pass

    return run


def stored(settings: Settings) -> list[Path]:
    return [path for path in settings.storage_dir.rglob("*") if path.is_file()]


async def upload(
    client: AsyncClient, headers: dict[str, str], *files: bytes
) -> list[dict[str, object]]:
    parts = [("files", (f"чек {n}.jpg", data, "image/jpeg")) for n, data in enumerate(files)]
    response = await client.post(URL, files=parts, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


async def test_full_cycle(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    settings: Settings,
    process,
) -> None:
    category = Category(name="Інше")
    session.add(category)
    await session.commit()
    data = image_bytes()

    [uploaded] = await upload(client, auth_headers, data)
    assert (uploaded["status"], uploaded["is_duplicate"]) == ("pending", False)
    url = f"{URL}/{uploaded['id']}"
    [again] = await upload(client, auth_headers, data)
    assert (again["id"], again["is_duplicate"]) == (uploaded["id"], True)

    await process()
    response = await client.get(url, headers=auth_headers)
    receipt = response.json()
    assert (receipt["status"], receipt["total"], receipt["confidence"]) == ("parsed", "6.35", 1.0)
    assert receipt["items"][0]["name"] == "Kuracie prsia" and "private text" not in response.text

    file = await client.get(f"{url}/file", headers=auth_headers)
    assert (file.content, file.headers["content-type"]) == (data, "image/jpeg")

    confirmed = await client.post(
        f"{url}/confirm",
        json={"amount": "7.00", "category_id": category.id},
        headers=auth_headers,
    )
    assert confirmed.json()["status"] == "confirmed"
    expense = await client.get(
        f"/api/v1/expenses/{confirmed.json()['expense_id']}", headers=auth_headers
    )
    assert (expense.json()["amount"], expense.json()["category"]["name"]) == ("7.00", "Інше")
    assert (await client.post(f"{url}/reprocess", headers=auth_headers)).status_code == 409

    listed = await client.get(URL, params={"status": "confirmed"}, headers=auth_headers)
    assert [item["id"] for item in listed.json()["items"]] == [uploaded["id"]]

    assert (await client.delete(url, headers=auth_headers)).status_code == 204
    assert (await client.get(url, headers=auth_headers)).status_code == 404
    assert (await client.get("/api/v1/expenses", headers=auth_headers)).json()["total"] == 0
    assert stored(settings) == []


async def test_failed_receipt_can_be_processed_again(
    client: AsyncClient, auth_headers: dict[str, str], process
) -> None:
    [uploaded] = await upload(client, auth_headers, image_bytes())
    url = f"{URL}/{uploaded['id']}"
    assert (await client.post(f"{url}/confirm", headers=auth_headers)).status_code == 409

    await process(None)
    failed = (await client.get(url, headers=auth_headers)).json()
    assert (failed["status"], failed["error_message"]) == ("failed", "not_a_receipt")

    retried = await client.post(f"{url}/reprocess", headers=auth_headers)
    assert (retried.json()["status"], retried.json()["error_message"]) == ("pending", None)
    await process()
    assert (await client.get(url, headers=auth_headers)).json()["status"] == "parsed"


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", ""), ("get", "/file"), ("post", "/confirm"), ("post", "/reprocess"), ("delete", "")],
)
async def test_foreign_receipt_is_not_found(
    client: AsyncClient,
    auth_headers: dict[str, str],
    other_user: User,
    settings: Settings,
    method: str,
    path: str,
) -> None:
    [uploaded] = await upload(client, auth_headers, image_bytes())
    stranger = {"Authorization": f"Bearer {create_access_token(other_user.id, settings)}"}

    response = await client.request(method, f"{URL}/{uploaded['id']}{path}", headers=stranger)

    assert (response.status_code, response.json()["error"]["code"]) == (404, "receipt_not_found")
    assert len(stored(settings)) == 1


async def test_one_bad_file_rejects_the_whole_upload(
    client: AsyncClient, auth_headers: dict[str, str], settings: Settings
) -> None:
    for bad, code in (
        (b"not a picture", "unsupported_file_type"),
        (bytes(1024 * 1024 + 5), "file_too_large"),
    ):
        files = [("files", ("a.jpg", image_bytes(), "image/jpeg")), ("files", ("b", bad, "x/y"))]
        response = await client.post(URL, files=files, headers=auth_headers)

        assert (response.status_code, response.json()["error"]["code"]) == (422, code)
        assert stored(settings) == []
