from typing import Protocol


class ReceiptNotifier(Protocol):
    """Tells the user how recognition ended. The worker does not know who implements it."""

    async def notify(self, receipt_id: int) -> None: ...
