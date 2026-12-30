"""Oxirgi router: tushunarsiz xabar va eskirgan tugmalar javobsiz qolmaydi."""

from aiogram import Router
from aiogram.types import CallbackQuery, Message

from ..clinic import Clinic
from ..models import Staff, User
from ..ui import main_menu
from .start import begin

router = Router()


@router.message()
async def unknown(message: Message, clinic: Clinic, user: User | None, staff: Staff | None) -> None:
    if user is None:
        await begin(message, clinic)
        return
    await message.answer("Pastdagi tugmalardan birini tanlang 👇", reply_markup=main_menu(staff))


@router.callback_query()
async def outdated(query: CallbackQuery, clinic: Clinic, user: User | None, staff: Staff | None) -> None:
    if user is None:
        await begin(query, clinic)
    elif query.message:
        await query.message.answer("Kerakli bo‘limni tanlang 👇", reply_markup=main_menu(staff))
