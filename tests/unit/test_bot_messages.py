from datetime import UTC, datetime

from aiogram.types import CallbackQuery, Chat, InaccessibleMessage, User

from app.bot.messages import show


async def test_a_message_too_old_to_edit_is_left_alone() -> None:
    message = InaccessibleMessage(chat=Chat(id=1, type="private"), message_id=1)
    query = CallbackQuery(
        id="1",
        from_user=User(id=1, is_bot=False, first_name="Тест"),
        chat_instance="1",
        message=message,
        data=str(datetime.now(UTC).year),
    )

    await show(query, "нова", None)  # no bot is attached: any request would raise
