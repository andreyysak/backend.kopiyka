from datetime import UTC, datetime, timedelta

import pytest

from app.core import telegram_auth

TOKEN = "123456:test-token"
FIELDS = {
    "id": "42",
    "first_name": "Андрій",
    "username": "kopiyka_user",
    "auth_date": "1797163200",
}
# Computed independently with `openssl dgst`, not with the code under test
SIGNATURE = "f8d5f5b9403a6ed77ea17eac35a4504032df2083d8390f158c72e4a576372065"
SIGNED_AT = datetime.fromtimestamp(1797163200, UTC)


def test_reference_signature() -> None:
    assert telegram_auth.sign(FIELDS, TOKEN) == SIGNATURE
    assert telegram_auth.is_valid(FIELDS, SIGNATURE, TOKEN, now=SIGNED_AT)


@pytest.mark.parametrize(
    ("fields", "signature", "token"),
    [
        (FIELDS | {"id": "43"}, SIGNATURE, TOKEN),
        (FIELDS, "0" * 64, TOKEN),
        (FIELDS, "підпис", TOKEN),
        (FIELDS, SIGNATURE, "654321:other-token"),
    ],
)
def test_tampering_is_rejected(fields: dict[str, str], signature: str, token: str) -> None:
    assert not telegram_auth.is_valid(fields, signature, token, now=SIGNED_AT)


@pytest.mark.parametrize("age", [timedelta(hours=24, seconds=1), timedelta(minutes=-6)])
def test_stale_or_future_data_is_rejected(age: timedelta) -> None:
    assert not telegram_auth.is_valid(FIELDS, SIGNATURE, TOKEN, now=SIGNED_AT + age)
