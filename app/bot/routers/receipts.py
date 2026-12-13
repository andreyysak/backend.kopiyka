"""Receipt photos and documents."""

import asyncio

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.types import Document, Message, PhotoSize
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.albums import Albums
from app.bot.formatting import summary
from app.bot.keyboards.links import link_keyboard
from app.core.config import Settings
from app.db.models import Receipt, ReceiptSource, ReceiptStatus, User
from app.receipts.storage import Storage
from app.services.expenses import ExpenseService
from app.services.receipts import ReceiptService, TelegramMeta

# The Bot API does not let bots download anything larger
TELEGRAM_LIMIT_MB = 20

PROCESSING = "⏳ Обробляю чек..."
IN_PROGRESS = "⏳ Цей чек уже в обробці."
UNSUPPORTED = "Я приймаю фото чека, зображення або PDF."


async def _accept(
    message: Message,
    file: PhotoSize | Document,
    filename: str | None,
    *,
    bot: Bot,
    session: AsyncSession,
    user: User,
    settings: Settings,
    files: Storage,
    queued: asyncio.Event | None,
    albums: Albums,
) -> None:
    limit_mb = min(settings.max_upload_mb, TELEGRAM_LIMIT_MB)
    if (file.file_size or 0) > limit_mb * 1024 * 1024:
        await message.reply(f"Файл завеликий: приймаю до {limit_mb} МБ.")
        return

    async def take() -> tuple[Receipt, bool]:
        """Store the file; False if this receipt needs no (new) recognition."""
        buffer = await bot.download(file.file_id)
        assert buffer is not None  # no destination given: aiogram returns a buffer
        service = ReceiptService(session, files, settings, queued)
        meta = TelegramMeta(
            file_id=file.file_id,
            file_unique_id=file.file_unique_id,
            chat_id=message.chat.id,
            message_id=message.message_id,
        )
        result = await service.ingest(
            user,
            buffer.read(),
            filename=filename,
            source=ReceiptSource.TELEGRAM,
            tg_meta=meta,
        )
        receipt = result.receipt
        if not result.is_duplicate:
            return receipt, True
        if receipt.status in (ReceiptStatus.PENDING, ReceiptStatus.PROCESSING):
            return receipt, False
        if receipt.status != ReceiptStatus.FAILED and await service.expense_id(receipt):
            return receipt, False
        # It failed, or the user removed its expense: sending it again means "try again"
        await service.requeue(receipt, meta)
        return receipt, True

    if message.media_group_id:
        with albums.receiving(message) as album:
            _, accepted = await take()
            if accepted:
                album.accepted += 1
            else:
                album.known += 1
        return

    receipt, accepted = await take()
    if accepted:
        # The worker sees the receipt only after commit, so the reply id is saved in time
        reply = await message.reply(PROCESSING)
        receipt.tg_reply_message_id = reply.message_id
    else:
        await _already_added(message, session, user, files, settings, receipt)


async def _already_added(
    message: Message,
    session: AsyncSession,
    user: User,
    files: Storage,
    settings: Settings,
    receipt: Receipt,
) -> None:
    expense_id = await ReceiptService(session, files, settings).expense_id(receipt)
    if expense_id is None:
        await message.reply(IN_PROGRESS)
        return
    expense = await ExpenseService(session).get(user.id, expense_id)
    url = f"{settings.frontend_url.rstrip('/')}/expenses/{expense_id}"
    text = "☝️ Цей чек вже додано.\n\n" + summary(expense, user.timezone)
    keyboard = link_keyboard("Відкрити витрату", url)
    if keyboard is None:
        text += f"\n\n{url}"
    await message.reply(text, reply_markup=keyboard)


async def on_photo(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    user: User,
    settings: Settings,
    files: Storage,
    queued: asyncio.Event | None,
    albums: Albums,
) -> None:
    assert message.photo
    await _accept(
        message,
        message.photo[-1],  # the largest size
        None,
        bot=bot,
        session=session,
        user=user,
        settings=settings,
        files=files,
        queued=queued,
        albums=albums,
    )


async def on_document(
    message: Message,
    bot: Bot,
    session: AsyncSession,
    user: User,
    settings: Settings,
    files: Storage,
    queued: asyncio.Event | None,
    albums: Albums,
) -> None:
    document = message.document
    assert document
    mime = document.mime_type or ""
    if not (mime.startswith("image/") or mime == "application/pdf"):
        await message.reply(UNSUPPORTED)
        return
    await _accept(
        message,
        document,
        document.file_name,
        bot=bot,
        session=session,
        user=user,
        settings=settings,
        files=files,
        queued=queued,
        albums=albums,
    )


def create_router() -> Router:
    router = Router(name="receipts")
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    router.message.register(on_photo, F.photo)
    router.message.register(on_document, F.document)
    return router
