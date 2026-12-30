"""Sana, telefon va ism bilan ishlash."""

import re
from datetime import date, datetime

WEEKDAYS = ("Du", "Se", "Ch", "Pa", "Ju", "Sh", "Ya")
WEEKDAYS_LONG = ("dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba")
MONTHS = (
    "yanvar", "fevral", "mart", "aprel", "may", "iyun",
    "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr",
)  # fmt: skip


def long_date(day: date) -> str:
    return f"{day.day}-{MONTHS[day.month - 1]}, {WEEKDAYS_LONG[day.weekday()]}"


def when(moment: datetime) -> str:
    return f"{long_date(moment.date())}, soat {moment:%H:%M}"


def parse_date(text: str) -> date | None:
    match = re.fullmatch(r"\s*(\d{1,2})[.\-/\s](\d{1,2})[.\-/\s](\d{4})\s*", text)
    if not match:
        return None
    day, month, year = map(int, match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_period(text: str) -> tuple[date, date] | None:
    """«05.01.2027» yoki «05.01.2027 - 12.01.2027»."""
    found = re.findall(r"\d{1,2}[./]\d{1,2}[./]\d{4}", text)
    days = [parse_date(item) for item in found]
    if len(days) not in (1, 2) or None in days:
        return None
    return (days[0], days[-1]) if days[0] <= days[-1] else None


def normalize_phone(text: str) -> str | None:
    digits = re.sub(r"\D", "", text)
    if len(digits) == 9:
        digits = "998" + digits
    return f"+{digits}" if 10 <= len(digits) <= 15 else None


def clean_name(text: str) -> str | None:
    """Kamida ism va familiya, faqat harflar."""
    name = " ".join(text.split())
    words = name.split(" ")
    ok = len(words) >= 2 and len(name) <= 100
    return name if ok and all(re.fullmatch(r"[^\W\d_]+(?:['‘’ʻʼ`.\-][^\W\d_]*)*", w) for w in words) else None


def add_months(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    month += 1
    for last in (day.day, 30, 29, 28):
        try:
            return date(year, month, last)
        except ValueError:
            continue
    raise AssertionError("unreachable")


def age_on(birth: date, day: date) -> int:
    return day.year - birth.year - ((day.month, day.day) < (birth.month, birth.day))
