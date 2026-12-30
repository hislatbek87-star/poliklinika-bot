"""Xodimlar menyusi: navbat, qabulni yopish, tahlil yuborish, e'lon, murojaatlar."""

from datetime import date, datetime, timedelta
from html import escape

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.callback_answer import CallbackAnswer
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import clock
from ..access import Role, audit
from ..booking import affected, change_status, close_period
from ..models import (
    ADMIN,
    ARRIVED,
    CANCELLED,
    CHILD,
    DOCTOR,
    DONE,
    LAB,
    NO_SHOW,
    NURSE,
    REGISTRAR,
    SELF,
    UPCOMING,
    Appointment,
    Broadcast,
    BroadcastDraft,
    Closure,
    Doctor,
    Feedback,
    LabResult,
    Patient,
    Sessions,
    Staff,
    StaffRequest,
    User,
)
from ..prevention import ADULT
from ..staffing import admins, approve
from ..ui import BTN_STAFF, NOT_MENU, ROLE_NAMES, Bk, Hc, Rs, St, grid, kb, main_menu, notify, show
from ..util import age_on, long_date, normalize_phone, parse_period, when
from .booking import DESK
from .feedback import rating_rows

router = Router()
QUEUE = (ADMIN, REGISTRAR, DOCTOR)
LABS = (ADMIN, REGISTRAR, LAB)
DRAFT_LIFE = timedelta(days=1)
MAX_FILE = 20 * 1024 * 1024
MARK = {"booked": "🕒", "confirmed": "✅", "arrived": "🚪", "done": "✔️", "no_show": "🚫"}
LABEL = {
    "booked": "kutilmoqda", "confirmed": "kelishini tasdiqlagan", "arrived": "keldi",
    "done": "qabul tugadi", "no_show": "kelmadi", "cancelled": "bekor qilingan",
}  # fmt: skip
HOME = [("⬅️ Xodimlar menyusi", "staff")]


class Lab(StatesGroup):
    phone = State()
    file = State()
    confirm = State()


class Close(StatesGroup):
    period = State()
    confirm = State()


class Announce(StatesGroup):
    body = State()
    confirm = State()


@router.message(F.text == BTN_STAFF, Role())
@router.callback_query(F.data == "staff", Role())
async def menu(event: Message | CallbackQuery, state: FSMContext, staff: Staff) -> None:
    await state.clear()
    items = [
        (DESK, "➕ Bemorni yozish", St(act="desk")),
        (QUEUE, "📋 Navbat", St(act="queue")),
        ((ADMIN, REGISTRAR, DOCTOR, NURSE), "🏠 Uyga chaqiruvlar", Hc(act="list")),
        (LABS, "🧪 Tahlil natijasini yuborish", St(act="lab")),
        (DESK, "⛔ Qabulni vaqtincha yopish", St(act="close")),
        ((ADMIN,), "📣 E’lon yuborish", St(act="news")),
        ((ADMIN,), "💬 Baholar va murojaatlar", St(act="letters")),
        ((ADMIN,), "👥 Xodim so‘rovlari", St(act="joins")),
    ]
    rows = [[(label, data)] for roles, label, data in items if staff.role in roles]
    await show(event, f"🗂 <b>{escape(staff.name)}</b>", rows)


# --- Navbat ------------------------------------------------------------------------------------


async def doctor_buttons(s: AsyncSession, act: str) -> list:
    found = await s.scalars(select(Doctor).where(Doctor.active).order_by(Doctor.id))
    return grid([(f"{d.name} · {d.specialty}", St(act=act, id=d.id)) for d in found], 1)


@router.callback_query(St.filter(F.act == "queue"), Role(*QUEUE))
async def queue(query: CallbackQuery, callback_data: St, s: AsyncSession, staff: Staff) -> None:
    doctor_id = staff.doctor_id if staff.role == DOCTOR else callback_data.id
    doctor = await s.get(Doctor, doctor_id) if doctor_id else None
    if not doctor:
        await show(query, "Qaysi shifokor navbati?", [*await doctor_buttons(s, "queue"), HOME])
        return
    day = date.fromisoformat(callback_data.day) if callback_data.day else clock.today()
    start = datetime.combine(day, datetime.min.time())
    found = list(
        await s.scalars(
            select(Appointment)
            .where(
                Appointment.doctor_id == doctor.id,
                Appointment.status != CANCELLED,
                Appointment.start_at >= start,
                Appointment.start_at < start + timedelta(days=1),
            )
            .order_by(Appointment.start_at)
        )
    )
    await audit(s, query, "queue_viewed", doctor.id)
    buttons = [
        (f"{MARK[a.status]} {a.start_at:%H:%M} · {a.patient.name}", St(act="visit", id=a.id)) for a in found
    ]
    text = f"📋 <b>{escape(doctor.name)}</b>\n{long_date(day)}\n\n" + (
        f"Yozilganlar: {len(found)}\n🕒 kutilmoqda  ✅ tasdiqlagan  🚪 keldi  ✔️ tugadi  🚫 kelmadi"
        if found
        else "Hech kim yozilmagan."
    )

    def to(shift: int) -> St:
        return St(act="queue", id=doctor.id, day=(day + timedelta(days=shift)).isoformat())

    move = [("◀️ Oldingi kun", to(-1)), ("🔄", to(0)), ("Keyingi kun ▶️", to(1))]
    others = [] if staff.role == DOCTOR else [("⬅️ Shifokorlar", St(act="queue"))]
    await show(query, text, [*grid(buttons, 1), move, others, HOME])


async def visible_visit(s: AsyncSession, staff: Staff, appointment_id: int) -> Appointment | None:
    a = await s.get(Appointment, appointment_id, populate_existing=True)
    return a if a and (staff.role != DOCTOR or a.doctor_id == staff.doctor_id) else None


@router.callback_query(St.filter(F.act == "visit"), Role(*QUEUE))
async def visit(query: CallbackQuery, callback_data: St, s: AsyncSession, staff: Staff) -> None:
    a = await visible_visit(s, staff, callback_data.id)
    if not a:
        await queue(query, St(act="queue"), s, staff)
        return
    await audit(s, query, "visit_viewed", a.id)
    rows = []
    if a.status in UPCOMING:
        rows = [
            [("🚪 Keldi", St(act="arrived", id=a.id)), ("🚫 Kelmadi", St(act="no_show", id=a.id))],
            [("✔️ Qabul tugadi", St(act="done", id=a.id))],
            [("❌ Bekor qilish", St(act="drop", id=a.id))],
        ]
    elif a.status == ARRIVED:
        rows = [[("✔️ Qabul tugadi", St(act="done", id=a.id))]]
    back = St(act="queue", id=a.doctor_id, day=a.start_at.date().isoformat())
    await show(
        query,
        f"🎫 № {a.ticket}\n👤 <b>{escape(a.patient.name)}</b>, {a.patient.birth_date:%d.%m.%Y}\n"
        f"📱 {a.patient.contact}\n🩺 {escape(a.doctor.name)}\n🗓 {when(a.start_at)}\n\n"
        f"Holati: {LABEL[a.status]}"
        + ("" if a.patient.user_id else "\n📵 Botda yo‘q: xabar va eslatma bormaydi"),
        [*rows, [("⬅️ Navbat", back)]],
    )


@router.callback_query(St.filter(F.act == "drop"), Role(*QUEUE))
async def drop_ask(query: CallbackQuery, callback_data: St, s: AsyncSession, staff: Staff) -> None:
    a = await visible_visit(s, staff, callback_data.id)
    if not a or a.status not in UPCOMING:
        await visit(query, callback_data, s, staff)
        return
    await show(
        query, f"{escape(a.patient.name)}, {when(a.start_at)}.\nQabul bekor qilinsinmi? Bemorga xabar boradi.",
        [[("❌ Ha, bekor qilinsin", St(act="drop_ok", id=a.id))], [("⬅️ Yo‘q", St(act="visit", id=a.id))]],
    )  # fmt: skip


MOVES = {
    "arrived": (UPCOMING, ARRIVED),
    "no_show": (UPCOMING, NO_SHOW),
    "done": ((*UPCOMING, ARRIVED), DONE),
    "drop_ok": (UPCOMING, CANCELLED),
}


@router.callback_query(St.filter(F.act.in_(set(MOVES))), Role(*QUEUE))
async def move_visit(
    query: CallbackQuery, callback_data: St, s: AsyncSession, bot: Bot, staff: Staff, sessions: Sessions
) -> None:
    a = await visible_visit(s, staff, callback_data.id)
    allowed, new = MOVES[callback_data.act]
    changed = bool(a) and await change_status(s, a.id, allowed, new)
    await visit(query, callback_data, s, staff)
    if not changed:
        return
    reached = True
    if new == DONE:
        await notify(
            bot, sessions, a.patient.user_id,
            f"{escape(a.doctor.name)} qabulida bo‘ldingiz. Xizmatni baholang:",
            reply_markup=kb(rating_rows(a.id)),
        )  # fmt: skip
    elif new == CANCELLED:
        reached = await notify(bot, sessions, a.patient.user_id, *cancelled_text(a))
    if not reached:
        await query.message.answer(f"⚠️ Bemorga xabar yetmadi, qo‘ng‘iroq qiling: {a.patient.contact}")


def cancelled_text(a: Appointment) -> tuple[str]:
    return (
        f"⚠️ Qabulingiz poliklinika tomonidan bekor qilindi:\n{escape(a.doctor.name)}, {when(a.start_at)}, "
        f"{escape(a.patient.name)}.\n\nUzr so‘raymiz. Boshqa vaqtni tanlang.",
    )


# --- Qabulni yopish ----------------------------------------------------------------------------


@router.callback_query(St.filter(F.act == "close"), Role(*DESK))
async def close_doctor(query: CallbackQuery, callback_data: St, state: FSMContext, s: AsyncSession) -> None:
    await state.clear()
    doctor = await s.get(Doctor, callback_data.id) if callback_data.id else None
    if not doctor:
        await show(query, "Qaysi shifokor qabulini yopamiz?", [*await doctor_buttons(s, "close"), HOME])
        return
    found = list(
        await s.scalars(
            select(Closure)
            .where(Closure.doctor_id == doctor.id, Closure.date_to >= clock.today())
            .order_by(Closure.date_from)
        )
    )
    rows = [
        [(f"🔓 Ochish: {c.date_from:%d.%m.%Y} – {c.date_to:%d.%m.%Y}", St(act="reopen", id=c.id))]
        for c in found
    ]
    await state.set_state(Close.period)
    await state.set_data({"doctor": doctor.id})
    await show(
        query,
        f"⛔ <b>{escape(doctor.name)}</b>\n\nQaysi kunlarga yopamiz? Bir kun yoki oraliqni yozing.\n"
        "Masalan: <i>05.01.2027 - 12.01.2027</i>",
        [*rows, [("⬅️ Shifokorlar", St(act="close"))]],
    )


@router.callback_query(St.filter(F.act == "reopen"), Role(*DESK))
async def reopen(query: CallbackQuery, callback_data: St, state: FSMContext, s: AsyncSession) -> None:
    closure = await s.get(Closure, callback_data.id)
    doctor_id = closure.doctor_id if closure else 0
    await s.execute(delete(Closure).where(Closure.id == callback_data.id))
    await s.commit()
    await close_doctor(query, St(act="close", id=doctor_id), state, s)


@router.message(Close.period, NOT_MENU, Role(*DESK))
async def close_period_text(message: Message, state: FSMContext, s: AsyncSession) -> None:
    period = parse_period(message.text or "")
    if not period or period[1] < clock.today() or (period[1] - period[0]).days > 366:
        await message.answer(
            "Sanani tushunmadim yoki u o‘tib ketgan. Masalan: <i>05.01.2027 - 12.01.2027</i>"
        )
        return
    first, last = period
    doctor = await s.get(Doctor, (await state.get_data())["doctor"])
    count = await affected(s, doctor.id, first, last)
    await state.update_data(first=first.isoformat(), last=last.isoformat())
    await state.set_state(Close.confirm)
    await message.answer(
        f"⛔ <b>{escape(doctor.name)}</b>\n{first:%d.%m.%Y} – {last:%d.%m.%Y}\n\n"
        f"Shu kunlarga yozilganlar: <b>{count}</b>. Ularning qabuli bekor bo‘ladi va xabar boradi.",
        reply_markup=kb([[("⛔ Qabulni yopish", "close_ok")], HOME]),
    )


@router.callback_query(Close.confirm, F.data == "close_ok", Role(*DESK))
async def close_do(
    query: CallbackQuery, state: FSMContext, s: AsyncSession, bot: Bot, sessions: Sessions
) -> None:
    data = await state.get_data()
    await state.clear()
    first, last = date.fromisoformat(data["first"]), date.fromisoformat(data["last"])
    hit = await close_period(s, data["doctor"], first, last)
    await audit(s, query, "doctor_closed", data["doctor"])
    await show(
        query, f"✅ Qabul yopildi: {first:%d.%m.%Y} – {last:%d.%m.%Y}. Bekor qilingan: {len(hit)}.", [HOME]
    )
    missed = []
    for a in hit:
        rebook = kb([[("📅 Boshqa vaqt tanlash", Bk(step="docs", doctor=a.doctor_id))]])
        if not await notify(bot, sessions, a.patient.user_id, *cancelled_text(a), reply_markup=rebook):
            missed.append(f"{escape(a.patient.name)} — {a.patient.contact}")
    for i in range(0, len(missed), 30):
        await query.message.answer("⚠️ Xabar yetmadi, qo‘ng‘iroq qiling:\n" + "\n".join(missed[i : i + 30]))


# --- Tahlil natijasini yuborish ----------------------------------------------------------------


@router.callback_query(St.filter(F.act == "lab"), Role(*LABS))
async def lab_start(query: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(Lab.phone)
    await show(query, "Bemorning telefon raqamini yozing.\nMasalan: <i>90 123 45 67</i>", [HOME])


@router.message(Lab.phone, NOT_MENU, Role(*LABS))
async def lab_phone(message: Message, state: FSMContext, s: AsyncSession) -> None:
    phone = normalize_phone(message.text or "")
    if not phone:
        await message.answer("Raqam noto‘g‘ri. Masalan: <i>90 123 45 67</i>")
        return
    found = await s.scalars(select(Patient).join(User).where(User.phone == phone).order_by(Patient.id))
    today = clock.today()
    # Voyaga yetgan yaqinning natijasi birovning kabinetiga tushmaydi: u o'zi ro'yxatdan o'tadi.
    patients = [p for p in found if p.relation == SELF or age_on(p.birth_date, today) < ADULT]
    await audit(s, message, "lab_search", patients[0].id if patients else None)
    if not patients:
        await message.answer(
            f"{phone} botda ro‘yxatdan o‘tmagan. Bemor /start ni bosib raqamini tasdiqlashi kerak.\n"
            "Boshqa raqam yozing yoki /menu ni bosing."
        )
        return
    await state.update_data(found=[p.id for p in patients])
    buttons = [
        (
            f"{p.name} · {p.birth_date:%d.%m.%Y}{' · farzandi' if p.relation == CHILD else ''}",
            St(act="lab_for", id=p.id),
        )
        for p in patients
    ]
    await message.answer(
        "Bemorni tanlang. Ism va tug‘ilgan sanani yo‘llanma bilan solishtiring:",
        reply_markup=kb([*grid(buttons, 1), HOME]),
    )


@router.callback_query(Lab.phone, St.filter(F.act == "lab_for"), Role(*LABS))
async def lab_patient(query: CallbackQuery, callback_data: St, state: FSMContext, s: AsyncSession) -> None:
    # Tugmadagi raqamga ishonilmaydi: faqat shu telefon bo'yicha topilgan bemorlar.
    allowed = (await state.get_data()).get("found", [])
    patient = await s.get(Patient, callback_data.id) if callback_data.id in allowed else None
    if not patient:
        await lab_start(query, state)
        return
    await state.update_data(patient=patient.id)
    await state.set_state(Lab.file)
    await show(
        query, f"👤 <b>{escape(patient.name)}</b>\n\nNatijani PDF fayl qilib yuboring (20 MB gacha).", [HOME]
    )


@router.message(Lab.file, NOT_MENU, Role(*LABS))
async def lab_file(message: Message, state: FSMContext, s: AsyncSession) -> None:
    file = message.document
    if not file or file.mime_type != "application/pdf" or (file.file_size or 0) > MAX_FILE:
        await message.answer("PDF fayl kerak, 20 MB gacha. Rasm emas, fayl qilib yuboring.")
        return
    title = (message.caption or (file.file_name or "Tahlil natijasi").removesuffix(".pdf"))[:60]
    await state.update_data(file_id=file.file_id, title=title)
    await state.set_state(Lab.confirm)
    patient = await s.get(Patient, (await state.get_data())["patient"])
    if not patient:
        await state.clear()
        await message.answer("Bemor o‘z ma’lumotlarini o‘chirgan.")
        return
    await message.answer(
        f"Tekshiring:\n\n👤 <b>{escape(patient.name)}</b>, {patient.birth_date:%d.%m.%Y}\n"
        f"📱 {patient.contact}\n📄 {escape(title)}",
        reply_markup=kb([[("📤 Bemorga yuborish", "lab_ok")], HOME]),
    )


@router.callback_query(Lab.confirm, F.data == "lab_ok", Role(*LABS))
async def lab_send(
    query: CallbackQuery, state: FSMContext, s: AsyncSession, bot: Bot, sessions: Sessions
) -> None:
    data = await state.get_data()
    await state.clear()
    patient = await s.get(Patient, data["patient"])
    if not patient:
        await show(query, "Bemor o‘z ma’lumotlarini o‘chirgan, natija yuborilmadi.", [HOME])
        return
    result = LabResult(patient=patient, title=data["title"], file_id=data["file_id"], created_at=clock.now())
    s.add(result)
    await s.commit()
    await audit(s, query, "result_sent", result.id)
    # Xabarda tahlil nomi yozilmaydi: ekranda begona ko'rishi mumkin.
    reached = await notify(
        bot, sessions, patient.user_id, "🧪 Tahlil natijasi tayyor.",
        reply_markup=kb([[("📄 Yuklab olish", Rs(act="get", id=result.id))]]),
    )  # fmt: skip
    text = f"✅ Natija {escape(patient.name)} kabinetiga qo‘shildi."
    if not reached:
        text += f"\n⚠️ Xabar yetmadi, qo‘ng‘iroq qiling: {patient.contact}"
    await show(query, text, [[("🧪 Yana yuborish", St(act="lab"))], HOME])


# --- E'lon -------------------------------------------------------------------------------------


@router.callback_query(St.filter(F.act == "news"), Role(ADMIN))
async def news_start(query: CallbackQuery, state: FSMContext, s: AsyncSession) -> None:
    await state.clear()
    await state.set_state(Announce.body)
    recent = await s.scalars(select(Broadcast).order_by(Broadcast.id.desc()).limit(3))
    lines = [
        f"{b.created_at:%d.%m %H:%M} — {'tugadi' if b.finished else 'yuborilmoqda'}: "
        f"yetdi {b.sent}, yetmadi {b.failed}"
        for b in recent
    ]
    text = "📣 E’lon matnini bitta xabarda yozing. U barcha foydalanuvchilarga boradi."
    if lines:
        text += "\n\nOxirgi e’lonlar:\n" + "\n".join(lines)
    drafts = await s.scalars(
        select(BroadcastDraft)
        .where(
            BroadcastDraft.created_by != query.from_user.id,
            BroadcastDraft.created_at > clock.now() - DRAFT_LIFE,
        )
        .order_by(BroadcastDraft.id)
        .limit(5)
    )
    waiting = [(f"📝 Tasdiq kutmoqda: {d.created_at:%d.%m %H:%M}", St(act="draft", id=d.id)) for d in drafts]
    await show(query, text, [*grid(waiting, 1), HOME])


@router.message(Announce.body, NOT_MENU, Role(ADMIN))
async def news_body(message: Message, state: FSMContext, s: AsyncSession) -> None:
    if not message.text or len(message.text) > 3500:
        await message.answer("E’lon matn bo‘lishi kerak, 3500 belgigacha.")
        return
    count = await s.scalar(select(func.count()).select_from(User).where(User.reachable))
    await state.update_data(body=message.text)
    await state.set_state(Announce.confirm)
    await message.answer(f"📣 {escape(message.text)}")
    await message.answer(
        f"E’lon shunday ko‘rinadi. <b>{count}</b> kishiga yuborilsinmi? Yuborilgach, qaytarib bo‘lmaydi.",
        reply_markup=kb([[("📣 Yuborish", "news_ok")], HOME]),
    )


@router.callback_query(Announce.confirm, F.data == "news_ok", Role(ADMIN))
async def news_send(
    query: CallbackQuery, state: FSMContext, s: AsyncSession, bot: Bot, sessions: Sessions
) -> None:
    data = await state.get_data()
    await state.clear()
    others = await admins(s, besides=query.from_user.id)
    if others:
        await s.execute(delete(BroadcastDraft).where(BroadcastDraft.created_at <= clock.now() - DRAFT_LIFE))
        draft = BroadcastDraft(body=data["body"], created_by=query.from_user.id, created_at=clock.now())
        s.add(draft)
        await s.commit()
        await audit(s, query, "broadcast_drafted", draft.id)
        for chat_id in others:
            await notify(
                bot, sessions, chat_id, "📣 Yangi e’lon tasdig‘ingizni kutmoqda.",
                reply_markup=kb([[("O‘qish va tasdiqlash", St(act="draft", id=draft.id))]]),
            )  # fmt: skip
        await show(
            query,
            "✅ E’lon boshqa rahbarga yuborildi. U tasdiqlagach, hammaga tarqatiladi (24 soat kutadi).",
            [HOME],
        )
        return
    news = Broadcast(body=data["body"], created_by=query.from_user.id, created_at=clock.now())
    s.add(news)
    await s.commit()
    await audit(s, query, "broadcast", news.id)
    await show(query, "✅ E’lon navbatga qo‘yildi va yuborila boshlaydi. Tugagach, hisobot keladi.", [HOME])


async def fresh_draft(s: AsyncSession, draft_id: int, reader: int) -> BroadcastDraft | None:
    draft = await s.get(BroadcastDraft, draft_id, populate_existing=True)
    good = draft and draft.created_by != reader and draft.created_at > clock.now() - DRAFT_LIFE
    return draft if good else None


@router.callback_query(St.filter(F.act == "draft"), Role(ADMIN))
async def draft_show(query: CallbackQuery, callback_data: St, s: AsyncSession) -> None:
    draft = await fresh_draft(s, callback_data.id, query.from_user.id)
    if not draft:
        await show(query, "Bu e’lon allaqachon hal qilingan yoki muddati o‘tgan.", [HOME])
        return
    author = await s.scalar(select(Staff.name).where(Staff.telegram_id == draft.created_by))
    await query.message.answer(f"📣 {escape(draft.body)}")
    await query.message.answer(
        f"Yozgan: <b>{escape(author or '—')}</b>. Barcha foydalanuvchilarga yuborilsinmi?",
        reply_markup=kb(
            [
                [("📣 Tasdiqlayman", St(act="draft_ok", id=draft.id))],
                [("❌ Rad etish", St(act="draft_no", id=draft.id))],
            ]
        ),
    )


@router.callback_query(St.filter(F.act.in_({"draft_ok", "draft_no"})), Role(ADMIN))
async def draft_decide(
    query: CallbackQuery, callback_data: St, s: AsyncSession, bot: Bot, sessions: Sessions
) -> None:
    draft = await fresh_draft(s, callback_data.id, query.from_user.id)
    claimed = draft and await s.execute(delete(BroadcastDraft).where(BroadcastDraft.id == draft.id))
    if not claimed or not claimed.rowcount:
        await show(query, "Bu e’lon allaqachon hal qilingan yoki muddati o‘tgan.", [HOME])
        return
    agreed = callback_data.act == "draft_ok"
    if agreed:
        s.add(Broadcast(body=draft.body, created_by=draft.created_by, created_at=clock.now()))
    await s.commit()
    await audit(s, query, "broadcast" if agreed else "broadcast_rejected", draft.id)
    await show(query, "✅ Tasdiqlandi, e’lon tarqatilmoqda." if agreed else "E’lon rad etildi.", [HOME])
    await notify(
        bot, sessions, draft.created_by,
        "✅ E’loningiz tasdiqlandi va tarqatilmoqda." if agreed else "❌ E’loningiz boshqa rahbar tomonidan rad etildi.",
    )  # fmt: skip


# --- Xodim so'rovlari --------------------------------------------------------------------------


@router.callback_query(St.filter(F.act == "joins"), Role(ADMIN))
async def joins(query: CallbackQuery, s: AsyncSession) -> None:
    found = await s.scalars(select(StaffRequest).order_by(StaffRequest.rejected, StaffRequest.id).limit(50))
    buttons = [
        (
            f"{'❌' if r.rejected else '🕒'} {r.staff.name} · {ROLE_NAMES[r.staff.role]}",
            St(act="join", id=r.id),
        )
        for r in found
    ]
    text = "Xodimlar menyusiga kirmoqchi bo‘lganlar (❌ — rad etilgan):" if buttons else "So‘rov yo‘q."
    await show(query, text, [*grid(buttons, 1), HOME])


@router.callback_query(St.filter(F.act == "join"), Role(ADMIN))
async def join_show(query: CallbackQuery, callback_data: St, s: AsyncSession) -> None:
    r = await s.get(StaffRequest, callback_data.id, populate_existing=True)
    if not r:
        await show(query, "Bu so‘rov allaqachon hal qilingan.", [HOME])
        return
    await show(
        query,
        f"👤 <b>{escape(r.staff.name)}</b>, {ROLE_NAMES[r.staff.role]}\n📱 {r.staff.phone}\n"
        f'💬 <a href="tg://user?id={r.telegram_id}">Telegram profili</a>\n🕒 {r.created_at:%d.%m.%Y %H:%M}\n\n'
        "Tasdiqlashdan oldin xodimning o‘zidan so‘rang: botga hozir u kirdimi? "
        "Raqam boshqa odamga o‘tgan bo‘lishi mumkin.",
        [
            [("✅ Tasdiqlayman", St(act="join_ok", id=r.id))],
            [("❌ Rad etish", St(act="join_no", id=r.id))],
            [("⬅️ So‘rovlar", St(act="joins"))],
        ],
    )


@router.callback_query(St.filter(F.act == "join_ok"), Role(ADMIN))
async def join_accept(
    query: CallbackQuery, callback_data: St, s: AsyncSession, bot: Bot, sessions: Sessions
) -> None:
    person = await approve(s, callback_data.id)
    if not person:
        await show(query, "Bu so‘rov eskirgan yoki allaqachon hal qilingan.", [HOME])
        return
    await audit(s, query, "staff_approved", person.id)
    await show(query, f"✅ {escape(person.name)} xodimlar menyusiga kiritildi.", [HOME])
    await notify(
        bot, sessions, person.telegram_id, "✅ Rahbar tasdiqladi: «Xodimlar menyusi» ochildi.",
        reply_markup=main_menu(person),
    )  # fmt: skip


@router.callback_query(St.filter(F.act == "join_no"), Role(ADMIN))
async def join_refuse(query: CallbackQuery, callback_data: St, s: AsyncSession) -> None:
    r = await s.get(StaffRequest, callback_data.id, populate_existing=True)
    if r:
        r.rejected = True
        await s.commit()
        await audit(s, query, "staff_rejected", r.staff_id)
    await joins(query, s)


# --- Baholar va murojaatlar --------------------------------------------------------------------


@router.callback_query(St.filter(F.act == "letters"), Role(ADMIN))
async def letters(query: CallbackQuery, s: AsyncSession) -> None:
    since = clock.now() - timedelta(days=30)
    ratings = await s.execute(
        select(Doctor.name, func.avg(Feedback.rating), func.count())
        .join(Feedback, Feedback.doctor_id == Doctor.id)
        .where(Feedback.created_at >= since, Feedback.rating.is_not(None))
        .group_by(Doctor.name)
        .order_by(Doctor.name)
    )
    lines = [f"⭐ {float(average):.1f} ({count}) — {escape(name)}" for name, average, count in ratings]
    text = "<b>Oxirgi 30 kun baholari</b>\n" + ("\n".join(lines) or "Hali baho yo‘q.")
    found = await s.scalars(
        select(Feedback).where(Feedback.comment.is_not(None)).order_by(Feedback.id.desc()).limit(10)
    )
    text += "\n\n<b>Oxirgi murojaat va izohlar</b>"
    empty = True
    for f in found:
        empty = False
        stars = f" · {f.rating} ⭐" if f.rating else ""
        short = f.comment if len(f.comment) <= 250 else f.comment[:250] + "…"
        text += f"\n\n{f.created_at:%d.%m.%Y}{stars}\n{escape(short)}"
    await show(query, text + ("\nHali yo‘q." if empty else ""), [HOME])


@router.callback_query(F.data.in_({"close_ok", "lab_ok", "news_ok"}), Role())
async def repeated(_query: CallbackQuery, callback_answer: CallbackAnswer) -> None:
    """Ikki marta bosildi: birinchi bosish natijasi ekranda qoladi."""
    callback_answer.text = "Bu amal allaqachon bajarilgan yoki eskirgan."
    callback_answer.show_alert = True


@router.callback_query(F.data.startswith("s:"), Role())
async def stale(query: CallbackQuery, state: FSMContext, staff: Staff) -> None:
    """Eski tugma yoki bu rolga ruxsat etilmagan amal."""
    await menu(query, state, staff)
