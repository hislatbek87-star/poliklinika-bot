"""Mahalla va ko'cha bo'yicha shifokorni topish; manzil va aloqa. Ro'yxatdan o'tmaganlarga ham ochiq."""

from html import escape

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..clinic import Clinic
from ..models import Area, User
from ..ui import BTN_CONTACT, BTN_DOCTOR, Ar, Bk, grid, show

router = Router()


@router.message(F.text == BTN_DOCTOR)
async def my_doctor(
    message: Message, state: FSMContext, s: AsyncSession, clinic: Clinic, user: User | None
) -> None:
    await state.clear()
    if user and user.area:
        await show_area(message, user.area, True)
    else:
        await mahallas(message, s, clinic)


@router.callback_query(Ar.filter(F.act == "list"))
async def mahallas(event: Message | CallbackQuery, s: AsyncSession, clinic: Clinic) -> None:
    first: dict[str, int] = {}
    for area in await s.scalars(select(Area).order_by(Area.mahalla, Area.id)):
        first.setdefault(area.mahalla, area.id)
    if not first:
        await show(event, f"Hududlar ro‘yxati hali kiritilmagan. Ro‘yxatxona: {escape(clinic.phone)}")
        return
    await show(
        event, "Mahallangizni tanlang:",
        grid([(name, Ar(act="streets", id=area_id)) for name, area_id in first.items()], 2),
    )  # fmt: skip


@router.callback_query(Ar.filter(F.act == "streets"))
async def streets(query: CallbackQuery, callback_data: Ar, s: AsyncSession, clinic: Clinic) -> None:
    chosen = await s.get(Area, callback_data.id)
    if not chosen:
        await mahallas(query, s, clinic)
        return
    found = await s.scalars(select(Area).where(Area.mahalla == chosen.mahalla).order_by(Area.street))
    await show(
        query, f"<b>{escape(chosen.mahalla)}</b>\nKo‘changizni tanlang:",
        [*grid([(a.street, Ar(act="set", id=a.id)) for a in found], 1), [("⬅️ Mahallalar", Ar(act="list"))]],
    )  # fmt: skip


@router.callback_query(Ar.filter(F.act == "set"))
async def set_area(
    query: CallbackQuery, callback_data: Ar, s: AsyncSession, clinic: Clinic, user: User | None
) -> None:
    area = await s.get(Area, callback_data.id)
    if not area:
        await mahallas(query, s, clinic)
        return
    if user:
        user.area_id = area.id
        await s.commit()
    await show_area(query, area, user is not None)


async def show_area(event: Message | CallbackQuery, area: Area, registered: bool) -> None:
    text = (
        f"🏘 {escape(area.mahalla)}, {escape(area.street)}\n\n"
        f"🩺 Oilaviy shifokor: <b>{escape(area.doctor.name)}</b>\n🚪 {escape(area.doctor.room)}-xona"
    )
    if area.nurse:
        text += f"\n👩‍⚕️ Patronaj hamshira: <b>{escape(area.nurse.name)}</b>"
    rows = [[("🏘 Boshqa manzil", Ar(act="list"))]]
    if registered and area.doctor.active:
        rows.insert(0, [("📅 Qabuliga yozilish", Bk(step="days", doctor=area.doctor_id))])
    await show(event, text, rows)


@router.message(F.text == BTN_CONTACT)
async def contact(message: Message, state: FSMContext, clinic: Clinic) -> None:
    await state.clear()
    await message.answer(
        f"🏥 <b>{escape(clinic.name)}</b>\n\n📍 {escape(clinic.address)}\n🕒 {escape(clinic.hours)}\n"
        f"☎️ {escape(clinic.phone)}\n🚑 Tez yordam: {escape(clinic.emergency)}"
    )
    if clinic.latitude is not None and clinic.longitude is not None:
        await message.answer_location(clinic.latitude, clinic.longitude)
