"""How a recognition step reports failure to the worker."""


class RecognitionError(Exception):
    """This file cannot be recognised: retrying will not help. `code` is stored on the receipt."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class TransientError(Exception):
    """A temporary problem (network, 5xx, rate limit): worth another attempt."""
