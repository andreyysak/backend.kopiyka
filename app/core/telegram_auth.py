"""Signature check for Telegram Login Widget data.

https://core.telegram.org/widgets/login#checking-authorization
"""

import hashlib
import hmac
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

MAX_AGE = timedelta(hours=24)
CLOCK_SKEW = timedelta(minutes=5)


def sign(fields: Mapping[str, str], bot_token: str) -> str:
    """HMAC of the sorted `key=value` lines, keyed with SHA256 of the bot token."""
    check_string = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret = hashlib.sha256(bot_token.encode()).digest()
    return hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()


def is_valid(
    fields: Mapping[str, str], received_hash: str, bot_token: str, *, now: datetime | None = None
) -> bool:
    """`fields` is everything the widget sent except `hash`."""
    if not hmac.compare_digest(sign(fields, bot_token).encode(), received_hash.encode()):
        return False
    try:
        signed_at = datetime.fromtimestamp(int(fields["auth_date"]), UTC)
    except (KeyError, ValueError, OverflowError, OSError):
        return False
    age = (now or datetime.now(UTC)) - signed_at
    return -CLOCK_SKEW <= age <= MAX_AGE
