from datetime import date
from decimal import Decimal

from sqlalchemy import Date, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ExchangeRate(Base):
    """Hryvnias for one unit of the currency on the day, as the National Bank published it.

    UAH itself is not stored: it is always 1.
    """

    __tablename__ = "exchange_rates"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    currency: Mapped[str] = mapped_column(String(3), primary_key=True)
    rate_to_uah: Mapped[Decimal] = mapped_column(Numeric(18, 8))
