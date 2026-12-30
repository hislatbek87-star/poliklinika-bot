"""Tugmalar, ekranni chizish va xabar yuborish."""

import asyncio
import logging
from typing import Any

from aiogram import Bot, F
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from sqlalchemy import update

from .models import ADMIN, DOCTOR, LAB, NURSE, REGISTRAR, Sessions, Staff, User

log = logging.getLogger(__name__)

BTN_BOOK = "📅 Shifokor qabuliga yozilish"
BTN_DOCTOR = "🩺 Mening shifokorim"
BTN_HOME = "🏠 Shifokorni uyga chaqirish"
BTN_RESULTS = "🧪 Tahlil natijalari"
BTN_PREVENTION = "💉 Emlash va skrining jadvali"
BTN_CONTACT = "📍 Manzil va aloqa"
BTN_CABINET = "👤 Shaxsiy kabinet"
BTN_FEEDBACK = "✍️ Taklif va murojaat"
BTN_STAFF = "🗂 Xodimlar menyusi"
ROLE_NAMES = {
    ADMIN: "rahbar", REGISTRAR: "ro‘yxatxona", DOCTOR: "shifokor", NURSE: "hamshira", LAB: "laboratoriya",
}  # fmt: skip
MENU_BUTTONS = {
    BTN_BOOK, BTN_DOCTOR, BTN_HOME, BTN_RESULTS, BTN_PREVENTION,
    BTN_CONTACT, BTN_CABINET, BTN_FEEDBACK, BTN_STAFF,
}  # fmt: skip
# Shakl to'ldirilayotganda bosh menyu tugmasi javob deb qabul qilinmasin
NOT_MENU = ~F.text.in_(MENU_BUTTONS)


class Bk(CallbackData, prefix="b"):
    """Yozilish ekranlari: manzilning o'zi tugmada, shuning uchun eski xabar ham ishlayveradi."""

    step: str
    doctor: int = 0
    slot: str = ""  # YYYYMMDD yoki YYYYMMDDHHMM
    patient: int = 0


class Dk(Bk, prefix="d"):
    """Xuddi shu ekranlar, faqat bemorni ro'yxatxona yozadi."""


class Ap(CallbackData, prefix="a"):
    act: str
    id: int = 0


class Ar(CallbackData, prefix="ar"):
    act: str
    id: int = 0


class Pt(CallbackData, prefix="p"):
    act: str
    id: int = 0


class Hc(CallbackData, prefix="h"):
    act: str
    id: int = 0


class Rs(CallbackData, prefix="r"):
    act: str
    id: int = 0


class Fb(CallbackData, prefix="f"):
    act: str
    id: int = 0
    rating: int = 0


class St(CallbackData, prefix="s"):
    act: str
    id: int = 0
    day: str = ""


Rows = list[list[tuple[str, CallbackData | str]]]


def kb(rows: Rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label, callback_data=data if isinstance(data, str) else data.pack())
                for label, data in row
            ]
            for row in rows
            if row
        ]
    )


def grid(buttons: list[tuple[str, CallbackData | str]], width: int) -> Rows:
    return [buttons[i : i + width] for i in range(0, len(buttons), width)]


def main_menu(staff: Staff | None) -> ReplyKeyboardMarkup:
    rows = [
        [BTN_BOOK, BTN_DOCTOR],
        [BTN_HOME, BTN_RESULTS],
        [BTN_PREVENTION, BTN_CONTACT],
        [BTN_CABINET, BTN_FEEDBACK],
    ]
    if staff:
        rows.append([BTN_STAFF])
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows], resize_keyboard=True
    )


async def show(event: Message | CallbackQuery, text: str, rows: Rows | None = None) -> None:
    """Tugma bosilgan bo'lsa o'sha xabarni yangilaydi, bo'lmasa yangi xabar yuboradi."""
    markup = kb(rows) if rows else None
    if isinstance(event, Message):
        await event.answer(text, reply_markup=markup)
        return
    if isinstance(event.message, Message) and event.message.text:
        try:
            await event.message.edit_text(text, reply_markup=markup)
            return
        except TelegramBadRequest as error:
            if "not modified" in error.message.lower():
                return
    if event.message:
        await event.message.answer(text, reply_markup=markup)


async def notify(bot: Bot, sessions: Sessions, chat_id: int | None, text: str, **kwargs: Any) -> bool:
    """Bot tashabbusi bilan xabar. Yetib bormasa False, hech qachon xato ko'tarmaydi."""
    if chat_id is None:  # bemor botda yo'q
        return False
    for attempt in range(3):
        try:
            await bot.send_message(chat_id, text, **kwargs)
            return True
        except TelegramRetryAfter as error:
            if attempt == 2 or error.retry_after > 60:
                log.warning("flood limit, chat %s: %s s", chat_id, error.retry_after)
                return False
            await asyncio.sleep(error.retry_after)
        except TelegramForbiddenError:
            async with sessions() as s:
                await s.execute(update(User).where(User.id == chat_id).values(reachable=False))
                await s.commit()
            return False
        except TelegramAPIError as error:
            log.warning("cannot notify %s: %s", chat_id, type(error).__name__)
            return False
    return False
