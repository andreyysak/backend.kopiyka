from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, File, Query, Response, UploadFile, status

from app.api.deps import CurrentUser, ReceiptServiceDep, SettingsDep, StorageDep
from app.api.v1.schemas.receipts import (
    ReceiptConfirm,
    ReceiptPage,
    ReceiptRead,
    UploadedReceipt,
)
from app.core.exceptions import ValidationError
from app.db.models import Receipt, ReceiptSource, ReceiptStatus
from app.services.receipts import ReceiptService

router = APIRouter(prefix="/receipts", tags=["receipts"])

MAX_FILES = 10


async def _read(service: ReceiptService, receipt: Receipt) -> ReceiptRead:
    return ReceiptRead.of(receipt, await service.expense_id(receipt))


@router.post("", status_code=status.HTTP_201_CREATED, name="upload")
async def upload(
    files: Annotated[list[UploadFile], File()],
    user: CurrentUser,
    service: ReceiptServiceDep,
    settings: SettingsDep,
    storage: StorageDep,
) -> list[UploadedReceipt]:
    if len(files) > MAX_FILES:
        raise ValidationError(f"Не більше {MAX_FILES} файлів за раз", code="too_many_files")
    limit = settings.max_upload_mb * 1024 * 1024
    saved: list[str] = []
    results = []
    try:
        for file in files:
            data = await file.read(limit + 1)  # one byte more is enough to reject it
            result = await service.ingest(
                user, data, filename=file.filename, source=ReceiptSource.WEB
            )
            if not result.is_duplicate:
                saved.append(result.receipt.storage_key)
            results.append(result)
    except Exception:  # the transaction rolls back: take the files of this request with it
        for key in saved:
            await storage.delete(key)
        raise
    uploaded = []
    for result in results:
        receipt = await service.get(user.id, result.receipt.id)
        read = await _read(service, receipt)
        uploaded.append(UploadedReceipt(**read.model_dump(), is_duplicate=result.is_duplicate))
    return uploaded


@router.get("", name="list")
async def list_receipts(
    user: CurrentUser,
    service: ReceiptServiceDep,
    status_filter: Annotated[ReceiptStatus | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ReceiptPage:
    receipts, total = await service.search(user.id, status=status_filter, page=page, size=size)
    expense_ids = await service.receipts.expense_ids([receipt.id for receipt in receipts])
    items = [ReceiptRead.of(receipt, expense_ids.get(receipt.id)) for receipt in receipts]
    return ReceiptPage(items=items, total=total, page=page, size=size)


@router.get("/{receipt_id}", name="get")
async def get_receipt(
    receipt_id: int, user: CurrentUser, service: ReceiptServiceDep
) -> ReceiptRead:
    return await _read(service, await service.get(user.id, receipt_id))


@router.get(
    "/{receipt_id}/file",
    name="file",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
async def get_file(
    receipt_id: int, user: CurrentUser, service: ReceiptServiceDep, storage: StorageDep
) -> Response:
    receipt = await service.get(user.id, receipt_id)
    name = quote(receipt.original_filename or f"receipt-{receipt.id}")
    return Response(
        await storage.open(receipt.storage_key),
        media_type=receipt.mime_type,  # found from the content at upload
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{name}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.post("/{receipt_id}/confirm", name="confirm")
async def confirm(
    receipt_id: int,
    user: CurrentUser,
    service: ReceiptServiceDep,
    body: ReceiptConfirm | None = None,
) -> ReceiptRead:
    changes = body.model_dump(exclude_none=True) if body else None
    return await _read(service, await service.confirm(user.id, receipt_id, changes))


@router.post("/{receipt_id}/reprocess", name="reprocess")
async def reprocess(receipt_id: int, user: CurrentUser, service: ReceiptServiceDep) -> ReceiptRead:
    return await _read(service, await service.reprocess(user.id, receipt_id))


@router.delete("/{receipt_id}", status_code=status.HTTP_204_NO_CONTENT, name="delete")
async def delete_receipt(
    receipt_id: int,
    user: CurrentUser,
    service: ReceiptServiceDep,
    storage: StorageDep,
    background: BackgroundTasks,
) -> None:
    storage_key = await service.delete(user.id, receipt_id)
    # Runs after the response, so only once the deletion is committed
    background.add_task(storage.delete, storage_key)
