"""Poliklinika vaqti. Bazada hamma vaqt Toshkent vaqti bilan, mintaqasiz saqlanadi."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Tashkent")


def now() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None, microsecond=0)


def today() -> date:
    return now().date()
