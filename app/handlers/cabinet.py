"""Shaxsiy kabinet, yaqinlar, tahlil natijalari, emlash va skrining jadvali."""

from html import escape

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import clock
from ..access import Registered, attach_patient, audit, own_patient, own_patients
from ..clinic import Clinic
from ..models import CHILD, RELATIVE, SELF, LabResult, Patient, User
from ..prevention import ADULT, screenings, vaccinations
from ..ui import BTN_CABINET, BTN_PREVENTION, BTN_RESULTS, NOT_MENU, Ap, Pt, Rs, grid, show
from ..util import age_on, clean_name, parse_date
from .start import ASK_BIRTH, birth_error

router = Router()
router.message.filter(Registered())
router.callback_query.filter(Registered())

MAX_PATIENTS = 10


class AddPatient(StatesGroup):
    name = State()
    birth = State()


@router.message(F.text == BTN_CABINET)
@router.callback_query(F.data == "cabinet")
async def cabinet(event: Message | CallbackQuery, state: FSMContext, s: AsyncSession, user: User) -> None:
    await state.clear()
    me = (await own_patients(s, user))[0]
    area = f"\n🏘 {escape(user.area.mahalla)}, {escape(user.area.street)}" if user.area else ""
    await show(
        event,
        f"👤 <b>{escape(me.name)}</b>\n🎂 {me.birth_date:%d.%m.%Y}\n📱 {user.phone or '—'}{area}",
        [
            [("📋 Mening qabullarim", Ap(act="list"))],
            [("👨‍👩‍👧 Yaqinlarim", Pt(act="list"))],
            [("🗑 Ma’lumotlarimni o‘chirish", "delete_me")],
        ],
    )


# --- Yaqinlar ----------------------------------------------------------------------------------


@router.callback_query(Pt.filter(F.act == "list"))
async def relatives(event: Message | CallbackQuery, s: AsyncSession, user: User) -> None:
    others = [p for p in await own_patients(s, user) if p.relation != SELF]
    buttons = [(f"{p.name} · {p.birth_date:%d.%m.%Y}", Pt(act="show", id=p.id)) for p in others]
    text = (
        "Yaqinlaringizni qo‘shsangiz, ularni ham qabulga yozasiz va farzandingiz emlash muddatlarini "
        "eslatib turaman."
    )
    await show(
        event, text,
        [*grid(buttons, 1), [("➕ Yaqinimni qo‘shish", Pt(act="add"))], [("⬅️ Kabinet", "cabinet")]],
    )  # fmt: skip


@router.callback_query(Pt.filter(F.act == "show"))
async def relative(query: CallbackQuery, callback_data: Pt, s: AsyncSession, user: User) -> None:
    patient = await own_patient(s, user, callback_data.id)
    if not patient or patient.relation == SELF:
        await relatives(query, s, user)
        return
    await show(
        query, f"👤 <b>{escape(patient.name)}</b>\n🎂 {patient.birth_date:%d.%m.%Y}",
        [[("🗑 Ro‘yxatdan o‘chirish", Pt(act="del", id=patient.id))], [("⬅️ Yaqinlarim", Pt(act="list"))]],
    )  # fmt: skip


@router.callback_query(Pt.filter(F.act == "del"))
async def remove_ask(query: CallbackQuery, callback_data: Pt, s: AsyncSession, user: User) -> None:
    patient = await own_patient(s, user, callback_data.id)
    if not patient or patient.relation == SELF:
        await relatives(query, s, user)
        return
    await show(
        query,
        f"{escape(patient.name)} o‘chirilsinmi? Qabullari bekor bo‘ladi, botdagi tahlil natijalari ham o‘chadi.",
        [
            [("🗑 Ha, o‘chirilsin", Pt(act="del_ok", id=patient.id))],
            [("⬅️ Yo‘q, qolsin", Pt(act="show", id=patient.id))],
        ],
    )


@router.callback_query(Pt.filter(F.act == "del_ok"))
async def remove(query: CallbackQuery, callback_data: Pt, s: AsyncSession, user: User) -> None:
    patient = await own_patient(s, user, callback_data.id)
    if patient and patient.relation != SELF:
        await s.execute(delete(Patient).where(Patient.id == patient.id))
        await s.commit()
    await relatives(query, s, user)


@router.callback_query(Pt.filter(F.act == "add"))
async def add_start(query: CallbackQuery, state: FSMContext, s: AsyncSession, user: User) -> None:
    if len(await own_patients(s, user)) >= MAX_PATIENTS:
        await show(query, "Yaqinlar ro‘yxati to‘lgan.", [[("⬅️ Yaqinlarim", Pt(act="list"))]])
        return
    await state.set_state(AddPatient.name)
    await show(
        query,
        "Yaqiningizning familiya va ismini yozing.\nMasalan: <i>Karimova Laylo</i>\n\nTo‘xtatish: /cancel",
    )


@router.message(AddPatient.name, NOT_MENU)
async def add_name(message: Message, state: FSMContext) -> None:
    name = clean_name(message.text or "")
    if not name:
        await message.answer("Familiya va ism kerak, faqat harflar bilan.\nMasalan: <i>Karimova Laylo</i>")
        return
    await state.update_data(name=name)
    await state.set_state(AddPatient.birth)
    await message.answer(ASK_BIRTH)


@router.message(AddPatient.birth, NOT_MENU)
async def add_birth(message: Message, state: FSMContext, s: AsyncSession, user: User) -> None:
    if error := birth_error(message.text):
        await message.answer(error)
        return
    birth, name = parse_date(message.text), (await state.get_data())["name"]
    relation = CHILD if age_on(birth, clock.today()) < ADULT else RELATIVE
    await attach_patient(s, user, name, birth, relation)
    await s.commit()
    await state.clear()
    await message.answer(f"✅ {escape(name)} qo‘shildi.")
    await relatives(message, s, user)


# --- Tahlil natijalari -------------------------------------------------------------------------


@router.message(F.text == BTN_RESULTS)
async def open_results(message: Message, state: FSMContext, s: AsyncSession, user: User) -> None:
    await state.clear()
    await results(message, s, user)


@router.callback_query(Rs.filter(F.act == "list"))
async def results(event: Message | CallbackQuery, s: AsyncSession, user: User) -> None:
    found = await s.scalars(
        select(LabResult)
        .join(Patient)
        .where(Patient.user_id == user.id)
        .order_by(LabResult.created_at.desc(), LabResult.id.desc())
        .limit(20)
    )
    buttons = [
        (f"📄 {r.created_at:%d.%m.%Y} · {r.title} · {r.patient.name}", Rs(act="get", id=r.id)) for r in found
    ]
    if buttons:
        await show(event, "Yuklab olish uchun natijani tanlang:", grid(buttons, 1))
    else:
        await show(event, "Hozircha tahlil natijasi yo‘q. Tayyor bo‘lishi bilan shu yerga xabar yuboraman.")


@router.callback_query(Rs.filter(F.act == "get"))
async def get_result(query: CallbackQuery, callback_data: Rs, s: AsyncSession, user: User) -> None:
    result = await s.scalar(
        select(LabResult).join(Patient).where(LabResult.id == callback_data.id, Patient.user_id == user.id)
    )
    if not result:
        await results(query, s, user)
        return
    await query.message.answer_document(
        result.file_id, caption=f"{escape(result.title)}\n{escape(result.patient.name)}"
    )
    await audit(s, query, "result_opened", result.id)


# --- Emlash va skrining ------------------------------------------------------------------------


@router.message(F.text == BTN_PREVENTION)
async def open_prevention(
    message: Message, state: FSMContext, s: AsyncSession, clinic: Clinic, user: User
) -> None:
    await state.clear()
    await prevention(message, s, clinic, user)


@router.callback_query(Pt.filter(F.act == "plans"))
async def prevention(event: Message | CallbackQuery, s: AsyncSession, clinic: Clinic, user: User) -> None:
    patients = await own_patients(s, user)
    children = sum(age_on(p.birth_date, clock.today()) < ADULT for p in patients)
    toggle = "🔕 Eslatmalarni o‘chirish" if user.reminders else "🔔 Eslatmalarni yoqish"
    rows = [
        *grid([(p.name, Pt(act="plan", id=p.id)) for p in patients], 1),
        [("➕ Farzandimni qo‘shish", Pt(act="add"))] if not children else [],
        [(toggle, Pt(act="bell"))],
    ]
    await show(event, "Kimning jadvalini ko‘rsatay?", rows)


@router.callback_query(Pt.filter(F.act == "bell"))
async def bell(query: CallbackQuery, s: AsyncSession, clinic: Clinic, user: User) -> None:
    user.reminders = not user.reminders
    await s.commit()
    await prevention(query, s, clinic, user)


@router.callback_query(Pt.filter(F.act == "plan"))
async def plan(query: CallbackQuery, callback_data: Pt, s: AsyncSession, clinic: Clinic, user: User) -> None:
    patient = await own_patient(s, user, callback_data.id)
    if not patient:
        await prevention(query, s, clinic, user)
        return
    today = clock.today()
    age = age_on(patient.birth_date, today)
    lines = [f"<b>{escape(patient.name)}</b>, {age} yosh", ""]
    if age < ADULT:
        lines[-1] = "💉 Emlash jadvali:\n"
        coming = False
        for vaccine, item in zip(clinic.vaccines, vaccinations(clinic, patient), strict=True):
            mark = "▫️" if item.due < today else "🔹" if coming else "👉"
            coming = coming or item.due >= today
            lines.append(
                f"{mark} {item.due:%d.%m.%Y} — <b>{escape(item.title)}</b> ({escape(vaccine.age)}): {escape(item.note)}"
            )
        lines.append(
            "\n▫️ muddati o‘tgan, 👉 navbatdagi. Emlangan-emlanmaganini bot bilmaydi: "
            "o‘tkazib yuborilgan bo‘lsa, shifokorga ayting."
        )
    elif found := screenings(clinic, patient, today):
        near = [item for item in found if age >= 39 or item.due.year == today.year]
        if near:
            lines[-1] = "🩺 Profilaktik skrining:\n"
            lines += [f"👉 {i.due:%d.%m.%Y} — <b>{escape(i.title)}</b>: {escape(i.note)}" for i in near]
        else:
            lines.append(f"Rejali skrining {min(i.due for i in found):%d.%m.%Y} dan boshlanadi.")
    lines.append("\nSanalar taxminiy, aniq kunni shifokor belgilaydi.")
    await show(query, "\n".join(lines), [[("⬅️ Orqaga", Pt(act="plans"))]])
