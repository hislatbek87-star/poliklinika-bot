"""Ro'yxatxona bemorni yozadi: telefon → bemor → shifokor, kun, vaqt (booking.py ekranlari) → talon."""

from datetime import date
from html import escape

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.callback_answer import CallbackAnswer
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..access import Role, audit
from ..booking import BookingError, SlotTaken, book
from ..clinic import Clinic
from ..models import SELF, Patient, Sessions, User
from ..ui import NOT_MENU, Ap, Dk, St, grid, kb, notify, show
from ..util import clean_name, normalize_phone, parse_date, when
from .booking import DESK, Desk, parse_slot, pick_doctor, specialties, ticket_text, times
from .start import ASK_BIRTH, birth_error

router = Router()
router.message.filter(Role(*DESK))
router.callback_query.filter(Role(*DESK))

HOME = [("⬅️ Xodimlar menyusi", "staff")]
ASK_NAME = "Bemorning familiya va ismini yozing.\nMasalan: <i>Karimov Anvar</i>"
FIRST = Dk(step="spec")


@router.callback_query(St.filter(F.act == "desk"))
async def begin(query: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(Desk.phone)
    await show(
        query, "Bemorning telefon raqamini yozing.\nMasalan: <i>90 123 45 67</i>",
        [[("Telefoni yo‘q", St(act="desk_new"))], HOME],
    )  # fmt: skip


@router.message(Desk.phone, NOT_MENU)
async def got_phone(message: Message, state: FSMContext, s: AsyncSession) -> None:
    phone = normalize_phone(message.text or "")
    if not phone:
        await message.answer("Raqam noto‘g‘ri. Masalan: <i>90 123 45 67</i>")
        return
    await state.set_data({"phone": phone})
    patients = await by_phone(s, phone)
    await audit(s, message, "desk_search", patients[0].id if patients else None)
    if not patients:
        await state.set_state(Desk.name)
        await message.answer(f"{phone} bo‘yicha bemor topilmadi, yangi yozamiz.\n\n{ASK_NAME}")
        return
    buttons = [(f"{p.name} · {p.birth_date:%d.%m.%Y}", St(act="desk_for", id=p.id)) for p in patients]
    await message.answer(
        "Kimni yozamiz?",
        reply_markup=kb([*grid(buttons, 1), [("➕ Boshqa bemor", St(act="desk_new"))], HOME]),
    )


async def by_phone(s: AsyncSession, phone: str) -> list[Patient]:
    """Shu raqam egasi va yaqinlari hamda ro'yxatxona avval yozgan bemorlar."""
    found = await s.scalars(
        select(Patient)
        .outerjoin(User, Patient.user_id == User.id)
        .where(or_(User.phone == phone, Patient.phone == phone))
        .order_by(Patient.id)
        .limit(30)
    )
    return list(found)


@router.callback_query(Desk.phone, St.filter(F.act == "desk_new"))
async def new_patient(query: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Desk.name)
    await show(query, ASK_NAME, [HOME])


@router.callback_query(Desk.phone, St.filter(F.act == "desk_for"))
async def known_patient(query: CallbackQuery, callback_data: St, state: FSMContext, s: AsyncSession) -> None:
    phone = (await state.get_data()).get("phone")
    if not phone or callback_data.id not in {p.id for p in await by_phone(s, phone)}:
        await begin(query, state)
        return
    await state.set_data({"patient": callback_data.id})
    await state.set_state(Desk.slot)
    await specialties(query, s, FIRST)


@router.message(Desk.name, NOT_MENU)
async def got_name(message: Message, state: FSMContext) -> None:
    name = clean_name(message.text or "")
    if not name:
        await message.answer("Familiya va ism kerak, faqat harflar bilan.\n" + ASK_NAME)
        return
    await state.update_data(name=name)
    await state.set_state(Desk.birth)
    await message.answer(ASK_BIRTH.replace("Tug‘ilgan sanangizni", "Bemorning tug‘ilgan sanasini"))


@router.message(Desk.birth, NOT_MENU)
async def got_birth(message: Message, state: FSMContext, s: AsyncSession) -> None:
    if error := birth_error(message.text):
        await message.answer(error)
        return
    await state.update_data(birth=parse_date(message.text).isoformat())
    await state.set_state(Desk.slot)
    await specialties(message, s, FIRST)


async def chosen(s: AsyncSession, state: FSMContext) -> Patient | None:
    """Tanlangan bemor. Yangi bemor bazaga faqat qabul bilan birga yoziladi."""
    data = await state.get_data()
    if "patient" in data:
        return await s.get(Patient, data["patient"])
    return Patient(
        name=data["name"],
        birth_date=date.fromisoformat(data["birth"]),
        phone=data.get("phone"),
        relation=SELF,
    )


@router.callback_query(Dk.filter(F.step == "who"), Desk.slot)
async def confirm(query: CallbackQuery, callback_data: Dk, state: FSMContext, s: AsyncSession) -> None:
    doctor = await pick_doctor(query, s, callback_data)
    if not doctor:
        return
    patient, start_at = await chosen(s, state), parse_slot(callback_data.slot)
    if not patient or not start_at:
        await begin(query, state)
        return
    await show(
        query,
        "Tekshiring:\n\n"
        f"👤 {escape(patient.name)}, {patient.birth_date:%d.%m.%Y}\n📱 {patient.contact}\n"
        f"🩺 {escape(doctor.name)}, {escape(doctor.specialty)}\n🗓 {when(start_at)}",
        [
            [("✅ Yozish", callback_data.model_copy(update={"step": "ok"}))],
            [("⬅️ Boshqa vaqt", Dk(step="times", doctor=doctor.id, slot=callback_data.slot[:8]))],
            HOME,
        ],
    )


@router.callback_query(Dk.filter(F.step == "ok"), Desk.slot)
async def save(
    query: CallbackQuery,
    callback_data: Dk,
    state: FSMContext,
    s: AsyncSession,
    bot: Bot,
    clinic: Clinic,
    sessions: Sessions,
) -> None:
    patient, start_at = await chosen(s, state), parse_slot(callback_data.slot)
    if not patient or not start_at:
        await begin(query, state)
        return
    s.add(patient)
    await s.flush()
    try:
        appointment, new = await book(s, clinic, callback_data.doctor, start_at, patient, by_desk=True)
    except BookingError as error:
        await s.rollback()  # yangi bemor ham saqlanmaydi
        s.expunge_all()
        if isinstance(error, SlotTaken):
            await times(query, callback_data, s, clinic, notice=f"⚠️ {error}\n\n")
        else:
            await show(query, f"⚠️ {error}", [[("⬅️ Boshqa shifokor", FIRST)], HOME])
        return
    await state.clear()
    text = ticket_text(appointment, clinic)
    reached = new and await notify(
        bot, sessions, patient.user_id, f"Ro‘yxatxona sizni qabulga yozdi.\n\n{text}",
        reply_markup=kb([[("❌ Qabulni bekor qilish", Ap(act="cancel", id=appointment.id))]]),
    )  # fmt: skip
    if reached:
        text += "\n\n✉️ Talon bemorga botda ham yuborildi."
    elif new:
        text += "\n\n📵 Bemorga xabar bormadi: talon raqami va vaqtni o‘zingiz ayting."
    await show(query, text, [[("➕ Yana bemor yozish", St(act="desk"))], HOME])
    await audit(s, query, "desk_booked", appointment.id)


@router.callback_query(Dk.filter(F.step == "ok"))
async def repeated(_query: CallbackQuery, callback_answer: CallbackAnswer) -> None:
    """Ikki marta bosildi: talon ekranda qoladi."""
    callback_answer.text = "Bu amal allaqachon bajarilgan yoki eskirgan."
    callback_answer.show_alert = True


@router.callback_query(Dk.filter())
@router.callback_query(St.filter(F.act.in_({"desk_new", "desk_for"})))
async def stale(query: CallbackQuery, state: FSMContext) -> None:
    await begin(query, state)
