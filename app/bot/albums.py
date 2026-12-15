"""An album arrives as separate messages: answer it once."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from aiogram.types import Message

QUIET_PERIOD = 1.0  # no new photos for this long: the album is complete


@dataclass
class Album:
    seen: int = 0
    pending: int = 0
    accepted: int = 0
    known: int = 0  # uploaded before


def _receipts(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} чек"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return f"{count} чеки"
    return f"{count} чеків"


class Albums:
    def __init__(
        self,
        quiet_period: float = QUIET_PERIOD,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.quiet_period = quiet_period
        self.sleep = sleep  # replaced in tests: real time makes them depend on machine speed
        self._open: dict[tuple[int, str], Album] = {}
        self._reports: set[asyncio.Task[None]] = set()

    @contextmanager
    def receiving(self, message: Message) -> Iterator[Album]:
        """Wrap the handling of one message of an album."""
        assert message.media_group_id
        key = (message.chat.id, message.media_group_id)
        album = self._open.get(key)
        if album is None:
            album = self._open[key] = Album()
            task = asyncio.create_task(self._report(key, album, message))
            self._reports.add(task)
            task.add_done_callback(self._reports.discard)
        album.seen += 1
        album.pending += 1
        try:
            yield album
        finally:
            album.pending -= 1

    async def _report(self, key: tuple[int, str], album: Album, message: Message) -> None:
        while True:
            seen = album.seen
            await self.sleep(self.quiet_period)
            if not album.pending and album.seen == seen:
                break
        del self._open[key]
        lines = []
        if album.accepted:
            lines.append(f"⏳ Прийнято {_receipts(album.accepted)}, обробляю...")
        if album.known:
            lines.append(f"☝️ Вже були додані раніше: {album.known}.")
        if lines:  # failures were answered one by one
            await message.answer("\n".join(lines))

    async def wait(self) -> None:
        """Until every open album is answered."""
        await asyncio.gather(*self._reports)
