"""Qabulga yozilish: mutaxassis → shifokor → kun → vaqt → bemor → talon."""

from datetime import datetime
from html import escape

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import clock
from ..access import Registered, Role, own_patient, own_patients
from ..booking import BookingError, SlotTaken, book, change_status, days
from ..clinic import Clinic
from ..models import (
    ADMIN,
    BOOKED,
    CANCELLED,
    CONFIRMED,
    REGISTRAR,
    UPCOMING,
    Appointment,
    Doctor,
    Patient,
    User,
)
from ..ui import BTN_BOOK, Ap, Bk, Dk, grid, show
from ..util import WEEKDAYS, long_date, when

router = Router()
router.message.filter(Registered())
router.callback_query.filter(Registered())

STATUS = {
    "booked": "🕒 kutilmoqda", "confirmed": "✅ kelishingiz tasdiqlangan", "arrived": "🚪 keldingiz",
    "done": "✔️ yakunlangan", "no_show": "🚫 kelmagansiz", "cancelled": "❌ bekor qilingan",
}  # fmt: skip

DESK = (ADMIN, REGISTRAR)
FIRST = Bk(step="spec")


class Desk(StatesGroup):
    """Ro'yxatxona bemorni yozmoqda (desk.py). slot — shifokor va vaqt tanlash ekranlari."""

    phone = State()
    name = State()
    birth = State()
    slot = State()


async def active_doctors(s: AsyncSession) -> list[Doctor]:
    return list(await s.scalars(select(Doctor).where(Doctor.active).order_by(Doctor.id)))


@router.message(F.text == BTN_BOOK)
async def open_booking(message: Message, state: FSMContext, s: AsyncSession) -> None:
    await state.clear()
    await specialties(message, s)


@router.callback_query(Bk.filter(F.step == "spec"))
@router.callback_query(Dk.filter(F.step == "spec"), Desk.slot, Role(*DESK))
async def specialties(event: Message | CallbackQuery, s: AsyncSession, callback_data: Bk = FIRST) -> None:
    link = type(callback_data)
    first: dict[str, int] = {}
    for doctor in await active_doctors(s):
        first.setdefault(doctor.specialty, doctor.id)
    buttons = [(name, link(step="docs", doctor=doctor_id)) for name, doctor_id in first.items()]
    home = [("⬅️ Xodimlar menyusi", "staff")] if link is Dk else []
    await show(event, "Qaysi mutaxassis kerak?", [*grid(buttons, 1), home])


@router.callback_query(Bk.filter(F.step == "docs"))
@router.callback_query(Dk.filter(F.step == "docs"), Desk.slot, Role(*DESK))
async def doctors(query: CallbackQuery, callback_data: Bk, s: AsyncSession, clinic: Clinic) -> None:
    link = type(callback_data)
    chosen = await s.get(Doctor, callback_data.doctor)
    found = [d for d in await active_doctors(s) if chosen and d.specialty == chosen.specialty]
    if not found:
        await specialties(query, s, callback_data)
        return
    if len(found) == 1:
        await show_days(query, s, found[0], len(found), clinic, link)
        return
    buttons = [(f"{d.name} · {d.room}-xona", link(step="days", doctor=d.id)) for d in found]
    await show(
        query, f"<b>{escape(chosen.specialty)}</b>\nShifokorni tanlang:",
        [*grid(buttons, 1), [("⬅️ Mutaxassislar", link(step="spec"))]],
    )  # fmt: skip


async def pick_doctor(query: CallbackQuery, s: AsyncSession, callback_data: Bk) -> Doctor | None:
    link = type(callback_data)
    doctor = await s.get(Doctor, callback_data.doctor)
    if doctor and doctor.active:
        return doctor
    await show(query, "Bu shifokor hozir qabul qilmayapti.", [[("Boshqa mutaxassis", link(step="spec"))]])
    return None


@router.callback_query(Bk.filter(F.step == "days"))
@router.callback_query(Dk.filter(F.step == "days"), Desk.slot, Role(*DESK))
async def open_days(query: CallbackQuery, callback_data: Bk, s: AsyncSession, clinic: Clinic) -> None:
    if doctor := await pick_doctor(query, s, callback_data):
        same = [d for d in await active_doctors(s) if d.specialty == doctor.specialty]
        await show_days(query, s, doctor, len(same), clinic, type(callback_data))


async def show_days(
    query: CallbackQuery, s: AsyncSession, doctor: Doctor, colleagues: int, clinic: Clinic, link: type[Bk]
) -> None:
    count = clinic.booking_days
    found = [d for d in await days(s, doctor, clock.today(), count) if d.free]
    head = f"<b>{escape(doctor.name)}</b>\n{escape(doctor.specialty)}, {escape(doctor.room)}-xona\n\n"
    back = ("⬅️ Shifokorlar", link(step="docs", doctor=doctor.id)) if colleagues > 1 else (
        "⬅️ Mutaxassislar", link(step="spec"))  # fmt: skip
    if not found:
        await show(query, head + f"Yaqin {count} kunda bo‘sh vaqt yo‘q. Boshqa shifokorni tanlang.", [[back]])
        return
    buttons = [
        (
            f"{WEEKDAYS[d.day.weekday()]} {d.day:%d.%m} · {len(d.free)} bo‘sh",
            link(step="times", doctor=doctor.id, slot=f"{d.day:%Y%m%d}"),
        )
        for d in found
    ]
    await show(query, head + "Qaysi kun qulay?", [*grid(buttons, 2), [back]])


@router.callback_query(Bk.filter(F.step == "times"))
@router.callback_query(Dk.filter(F.step == "times"), Desk.slot, Role(*DESK))
async def times(
    query: CallbackQuery, callback_data: Bk, s: AsyncSession, clinic: Clinic, notice: str = ""
) -> None:
    link = type(callback_data)
    doctor = await pick_doctor(query, s, callback_data)
    if not doctor:
        return
    day = parse_slot(callback_data.slot)
    found = await days(s, doctor, day.date(), 1) if day and day.date() >= clock.today() else []
    back = [("⬅️ Kunlar", link(step="days", doctor=doctor.id))]
    if not found or not found[0].free:
        await show(query, notice + "Bu kunda bo‘sh vaqt qolmagan. Boshqa kunni tanlang.", [back])
        return
    text = (
        f"{notice}<b>{escape(doctor.name)}</b>, {escape(doctor.room)}-xona\n{long_date(found[0].day)}\n\n"
        "Bo‘sh vaqtni tanlang:"
    )
    if found[0].busy:
        text += "\n\nBand: " + ", ".join(f"{slot:%H:%M}" for slot in found[0].busy)
    buttons = [
        (f"{slot:%H:%M}", link(step="who", doctor=doctor.id, slot=f"{slot:%Y%m%d%H%M}"))
        for slot in found[0].free
    ]
    await show(query, text, [*grid(buttons, 4), back])


def parse_slot(text: str) -> datetime | None:
    try:
        return datetime.strptime(text, "%Y%m%d%H%M" if len(text) > 8 else "%Y%m%d")  # noqa: DTZ007
    except ValueError:
        return None


@router.callback_query(Bk.filter(F.step == "who"))
async def who(query: CallbackQuery, callback_data: Bk, s: AsyncSession, user: User) -> None:
    patients = await own_patients(s, user)
    if len(patients) == 1:
        await confirm(query, callback_data.model_copy(update={"patient": patients[0].id}), s, user)
        return
    buttons = [(p.name, callback_data.model_copy(update={"step": "sum", "patient": p.id})) for p in patients]
    back = ("⬅️ Vaqtlar", Bk(step="times", doctor=callback_data.doctor, slot=callback_data.slot[:8]))
    await show(query, "Qabulga kim boradi?", [*grid(buttons, 1), [back]])


@router.callback_query(Bk.filter(F.step == "sum"))
async def confirm(query: CallbackQuery, callback_data: Bk, s: AsyncSession, user: User) -> None:
    doctor = await pick_doctor(query, s, callback_data)
    patient, start_at = await own_patient(s, user, callback_data.patient), parse_slot(callback_data.slot)
    if not doctor:
        return
    if not patient or not start_at:
        await specialties(query, s)
        return
    await show(
        query,
        "Tekshiring:\n\n"
        f"👤 {escape(patient.name)}\n🩺 {escape(doctor.name)}, {escape(doctor.specialty)}\n"
        f"🚪 {escape(doctor.room)}-xona\n🗓 {when(start_at)}",
        [
            [("✅ Yozilish", callback_data.model_copy(update={"step": "ok"}))],
            [("⬅️ Boshqa vaqt", Bk(step="times", doctor=doctor.id, slot=callback_data.slot[:8]))],
        ],
    )


def ticket_text(a: Appointment, clinic: Clinic) -> str:
    return (
        f"🎫 <b>Talon № {a.ticket}</b>\n\n"
        f"👤 {escape(a.patient.name)}\n🩺 {escape(a.doctor.name)}, {escape(a.doctor.specialty)}\n"
        f"🚪 <b>{escape(a.doctor.room)}-xona</b>\n🗓 <b>{when(a.start_at)}</b>\n"
        f"📍 {escape(clinic.address)}"
    )


@router.callback_query(Bk.filter(F.step == "ok"))
async def do_book(
    query: CallbackQuery, callback_data: Bk, s: AsyncSession, clinic: Clinic, user: User
) -> None:
    patient, start_at = await own_patient(s, user, callback_data.patient), parse_slot(callback_data.slot)
    if not patient or not start_at:
        await specialties(query, s)
        return
    try:
        appointment, _new = await book(s, clinic, callback_data.doctor, start_at, patient)
    except SlotTaken as error:
        s.expunge_all()
        await times(query, callback_data, s, clinic, notice=f"⚠️ {error}\n\n")
        return
    except BookingError as error:
        await show(query, f"⚠️ {error}", [[("📋 Mening qabullarim", Ap(act="list"))]])
        return
    text = ticket_text(appointment, clinic)
    if appointment.reminded_at is None:
        text += f"\n\nQabulga {clinic.reminder_hours} soat qolganda eslataman."
    await show(query, text, [[("❌ Qabulni bekor qilish", Ap(act="cancel", id=appointment.id))]])


# --- Mening qabullarim -------------------------------------------------------------------------


async def own_appointment(s: AsyncSession, user: User, appointment_id: int) -> Appointment | None:
    return await s.scalar(
        select(Appointment).join(Patient).where(Appointment.id == appointment_id, Patient.user_id == user.id)
    )


@router.callback_query(Ap.filter(F.act == "list"))
async def my_appointments(query: CallbackQuery, s: AsyncSession, user: User) -> None:
    today = datetime.combine(clock.today(), datetime.min.time())
    found = await s.scalars(
        select(Appointment)
        .join(Patient)
        .where(Patient.user_id == user.id, Appointment.start_at >= today, Appointment.status != CANCELLED)
        .order_by(Appointment.start_at)
    )
    buttons = [
        (f"{a.start_at:%d.%m %H:%M} · {a.doctor.specialty} · {a.patient.name}", Ap(act="show", id=a.id))
        for a in found
    ]
    text = "Kelgusi qabullaringiz:" if buttons else "Hozircha yozilgan qabulingiz yo‘q."
    await show(
        query, text,
        [*grid(buttons, 1), [("📅 Qabulga yozilish", Bk(step="spec"))], [("⬅️ Kabinet", "cabinet")]],
    )  # fmt: skip


@router.callback_query(Ap.filter(F.act == "show"))
async def one_appointment(
    query: CallbackQuery, callback_data: Ap, s: AsyncSession, clinic: Clinic, user: User
) -> None:
    a = await own_appointment(s, user, callback_data.id)
    if not a:
        await my_appointments(query, s, user)
        return
    rows = [[("⬅️ Qabullarim", Ap(act="list"))]]
    if a.status in UPCOMING and a.start_at > clock.now():
        rows.insert(0, [("❌ Qabulni bekor qilish", Ap(act="cancel", id=a.id))])
    await show(query, f"{ticket_text(a, clinic)}\n\nHolati: {STATUS[a.status]}", rows)


@router.callback_query(Ap.filter(F.act == "come"))
async def will_come(
    query: CallbackQuery, callback_data: Ap, s: AsyncSession, clinic: Clinic, user: User
) -> None:
    if await own_appointment(s, user, callback_data.id):
        await change_status(s, callback_data.id, (BOOKED,), CONFIRMED)
        s.expire_all()
    await one_appointment(query, callback_data, s, clinic, await s.get(User, query.from_user.id))


@router.callback_query(Ap.filter(F.act == "cancel"))
async def cancel_ask(
    query: CallbackQuery, callback_data: Ap, s: AsyncSession, clinic: Clinic, user: User
) -> None:
    a = await own_appointment(s, user, callback_data.id)
    if not a or a.status not in UPCOMING or a.start_at <= clock.now():
        await one_appointment(query, callback_data, s, clinic, user)
        return
    await show(
        query,
        f"{escape(a.doctor.name)}, {when(a.start_at)}.\nShu qabulni bekor qilasizmi?",
        [
            [("❌ Ha, bekor qilinsin", Ap(act="cancel_ok", id=a.id))],
            [("⬅️ Yo‘q, boraman", Ap(act="show", id=a.id))],
        ],
    )


@router.callback_query(Ap.filter(F.act == "cancel_ok"))
async def cancel_do(
    query: CallbackQuery, callback_data: Ap, s: AsyncSession, clinic: Clinic, user: User
) -> None:
    a = await own_appointment(s, user, callback_data.id)
    if not a or a.start_at <= clock.now() or a.status not in (*UPCOMING, CANCELLED):
        await one_appointment(query, callback_data, s, clinic, user)
        return
    await change_status(s, a.id, UPCOMING, CANCELLED)
    await show(
        query,
        f"Qabul bekor qilindi: {escape(a.doctor.name)}, {when(a.start_at)}.",
        [
            [("📅 Boshqa vaqtga yozilish", Bk(step="days", doctor=a.doctor_id))],
            [("⬅️ Qabullarim", Ap(act="list"))],
        ],
    )
