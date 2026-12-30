"""Shifokor yoki patronaj hamshirani uyga chaqirish."""

import logging
from contextlib import suppress
from datetime import timedelta
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, KeyboardButton, Message, ReplyKeyboardMarkup
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import clock
from ..access import Registered, Role, audit, own_patient, own_patients
from ..clinic import Clinic
from ..models import (
    ADMIN,
    DOCTOR,
    DONE,
    NEW,
    NURSE,
    REGISTRAR,
    REJECTED,
    TAKEN,
    HomeCall,
    Patient,
    Sessions,
    Staff,
    User,
)
from ..ui import BTN_HOME, NOT_MENU, Hc, grid, kb, main_menu, notify, show

log = logging.getLogger(__name__)
router = Router()
MEDICS = (ADMIN, REGISTRAR, DOCTOR, NURSE)
REJECTERS = (ADMIN, REGISTRAR)  # chaqiruv hammaga boradi: bitta xodim uni hamma uchun yopib qo'ymasin
DAY_LIMIT = 5  # bitta foydalanuvchining 24 soatdagi chaqiruvlari
REASONS = {"temp": "🌡 Harorat ko‘tarilgan", "move": "🛏 Harakatlanish qiyin"}
TARGETS = {DOCTOR: "Oilaviy shifokor", NURSE: "Patronaj hamshira"}
STATUS = {
    NEW: "🕒 qabul qilinishi kutilmoqda", TAKEN: "🚶 qabul qilindi",
    DONE: "✔️ bajarildi", REJECTED: "❌ rad etildi",
}  # fmt: skip
SKIP = "Yozish shart emas"
LOCATION_KB = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="📍 Joylashuvimni yuborish", request_location=True)]], resize_keyboard=True
)
DETAIL_KB = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=SKIP)]], resize_keyboard=True)


class Call(StatesGroup):
    patient = State()
    target = State()
    reason = State()
    address = State()
    detail = State()
    confirm = State()


@router.message(F.text == BTN_HOME, Registered())
async def begin(message: Message, state: FSMContext, s: AsyncSession, clinic: Clinic, user: User) -> None:
    await state.clear()
    warning = (
        f"🚑 Hushdan ketish, nafas qisishi, ko‘krakdagi kuchli og‘riq yoki kuchli qon ketishda kutmang, "
        f"darhol <b>{escape(clinic.emergency)}</b> ga qo‘ng‘iroq qiling."
    )
    await message.answer(warning)
    patients = await own_patients(s, user)
    if len(patients) == 1:
        await state.update_data(patient=patients[0].id)
        await ask_target(message, state)
        return
    await state.set_state(Call.patient)
    await show(message, "Kimga yordam kerak?", grid([(p.name, Hc(act="who", id=p.id)) for p in patients], 1))


@router.callback_query(Call.patient, Hc.filter(F.act == "who"), Registered())
async def got_patient(
    query: CallbackQuery, callback_data: Hc, state: FSMContext, s: AsyncSession, user: User
) -> None:
    if patient := await own_patient(s, user, callback_data.id):
        await state.update_data(patient=patient.id)
        await ask_target(query, state)


async def ask_target(event: Message | CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Call.target)
    await show(event, "Kimni chaqirasiz?", [[(label, f"target:{key}")] for key, label in TARGETS.items()])


@router.callback_query(Call.target, F.data.startswith("target:"), Registered())
async def got_target(query: CallbackQuery, state: FSMContext) -> None:
    target = query.data.partition(":")[2]
    if target not in TARGETS:
        return
    await state.update_data(target=target)
    await state.set_state(Call.reason)
    await show(
        query, "Nima bezovta qilyapti? Tugmani bosing yoki o‘zingiz qisqa yozing.",
        [[(label, f"reason:{key}")] for key, label in REASONS.items()],
    )  # fmt: skip


@router.callback_query(Call.reason, F.data.startswith("reason:"), Registered())
async def got_reason_button(query: CallbackQuery, state: FSMContext) -> None:
    if reason := REASONS.get(query.data.partition(":")[2]):
        await ask_address(query, state, reason)


@router.message(Call.reason, NOT_MENU)
async def got_reason(message: Message, state: FSMContext) -> None:
    if not message.text or len(message.text) > 500:
        await message.answer("Nima bezovta qilayotganini matn bilan, 500 belgigacha yozing.")
        return
    await ask_address(message, state, message.text)


async def ask_address(event: Message | CallbackQuery, state: FSMContext, reason: str) -> None:
    await state.update_data(reason=reason)
    await state.set_state(Call.address)
    message = event if isinstance(event, Message) else event.message
    await message.answer(
        "Qayerga boramiz?\n\n📍 Hozir bemor yonida bo‘lsangiz, pastdagi <b>«Joylashuvimni yuborish»</b> "
        "tugmasini bosing, manzil yozish shart emas.\n\n"
        "✍️ Boshqa joyda bo‘lsangiz, manzilni yozing. Masalan: <i>Bahor ko‘chasi, 12-uy, 5-xonadon</i>",
        reply_markup=LOCATION_KB,
    )


@router.message(Call.address, F.location)
async def got_location(message: Message, state: FSMContext, clinic: Clinic) -> None:
    region, pin = clinic.region, message.location
    if region and not region.covers(pin.latitude, pin.longitude):
        await message.answer(
            f"📍 Bu joylashuv xizmat hududidan tashqarida: uyga faqat <b>{escape(region.name)}</b> ichida boramiz.\n"
            "Bemor yonida bo‘lmasangiz, uning manzilini yozing.",
            reply_markup=LOCATION_KB,
        )
        return
    await state.update_data(latitude=message.location.latitude, longitude=message.location.longitude)
    await state.set_state(Call.detail)
    await message.answer(
        "📍 Joylashuv olindi. Uyni topish oson bo‘lishi uchun uy, xonadon yoki mo‘ljalni yozing.\n"
        "Masalan: <i>12-uy, 2-kirish, 5-xonadon</i>",
        reply_markup=DETAIL_KB,
    )


@router.message(Call.address, NOT_MENU)
async def got_address(message: Message, state: FSMContext, s: AsyncSession, staff: Staff | None) -> None:
    if not message.text or not 5 <= len(message.text) <= 300:
        await message.answer(
            "Joylashuvni yuboring yoki manzilni to‘liqroq yozing: ko‘cha, uy, xonadon.",
            reply_markup=LOCATION_KB,
        )
        return
    await state.update_data(address=message.text)
    await summary(message, state, s, staff)


@router.message(Call.detail, NOT_MENU)
async def got_detail(message: Message, state: FSMContext, s: AsyncSession, staff: Staff | None) -> None:
    if not message.text or len(message.text) > 300:
        await message.answer("Uy yoki xonadonni matn bilan yozing yoki pastdagi tugmani bosing.")
        return
    await state.update_data(address="" if message.text == SKIP else message.text)
    await summary(message, state, s, staff)


async def summary(message: Message, state: FSMContext, s: AsyncSession, staff: Staff | None) -> None:
    await state.set_state(Call.confirm)
    data = await state.get_data()
    patient = await s.get(Patient, data["patient"])
    if not patient:
        await state.clear()
        await message.answer("Bemor topilmadi. Qaytadan boshlang.", reply_markup=main_menu(staff))
        return
    await message.answer("Deyarli tayyor.", reply_markup=main_menu(staff))
    await message.answer(
        f"Tekshiring:\n\n👤 {escape(patient.name)}\n🩺 {TARGETS[data['target']]}\n"
        f"💬 {escape(data['reason'])}\n🏠 {place(data['address'], 'latitude' in data)}",
        reply_markup=kb([[("✅ Chaqirish", "call_ok")], [("❌ Kerak emas", "call_no")]]),
    )


def place(address: str, on_map: bool) -> str:
    return " · ".join(part for part in (escape(address), "📍 xaritadagi joylashuv" if on_map else "") if part)


@router.callback_query(Call.confirm, F.data == "call_no")
async def abandon(query: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await show(query, "Chaqiruv yuborilmadi.")


@router.callback_query(Call.confirm, F.data == "call_ok", Registered())
async def submit(
    query: CallbackQuery,
    state: FSMContext,
    s: AsyncSession,
    bot: Bot,
    clinic: Clinic,
    user: User,
    sessions: Sessions,
) -> None:
    data = await state.get_data()
    patient = await own_patient(s, user, data["patient"])
    await state.clear()
    if not patient:
        await show(query, "Bemor topilmadi. Bosh menyudan qaytadan boshlang.")
        return
    already = await s.scalar(
        select(HomeCall).where(HomeCall.patient_id == patient.id, HomeCall.status.in_((NEW, TAKEN)))
    )
    if already:
        await show(query, f"Bu bemor uchun chaqiruv № {already.id} bor. Holati: {STATUS[already.status]}")
        return
    recent = await s.scalar(
        select(func.count())
        .select_from(HomeCall)
        .join(Patient)
        .where(Patient.user_id == user.id, HomeCall.created_at > clock.now() - timedelta(days=1))
    )
    if recent >= DAY_LIMIT:
        await show(
            query,
            "Bir kunda yuboriladigan chaqiruvlar soni tugadi. "
            f"Iltimos, ro‘yxatxonaga qo‘ng‘iroq qiling: <b>{escape(clinic.phone)}</b>",
        )
        return
    call = HomeCall(
        patient=patient, target=data["target"], reason=data["reason"], address=data["address"],
        latitude=data.get("latitude"), longitude=data.get("longitude"), status=NEW, created_at=clock.now(),
    )  # fmt: skip
    s.add(call)
    await s.commit()
    reached = 0
    for chat_id, role in await receivers(s):
        if await notify(bot, sessions, chat_id, staff_text(call), reply_markup=kb(staff_rows(call, role))):
            reached += 1
            if call.latitude is not None:
                with suppress(TelegramAPIError):  # xarita bormasa ham qolgan xodimlarga xabar yetsin
                    await bot.send_location(chat_id, call.latitude, call.longitude)
    if reached:
        await show(query, f"✅ Chaqiruv № {call.id} yuborildi. Xodim qabul qilishi bilan xabar beraman.")
    else:
        log.error("home call %s reached nobody", call.id)
        await show(
            query,
            f"Chaqiruv № {call.id} saqlandi, lekin hozir xodimlarga yetib bormadi. "
            f"Iltimos, ro‘yxatxonaga qo‘ng‘iroq qiling: <b>{escape(clinic.phone)}</b>",
        )


@router.callback_query(
    F.data.in_({"call_ok", "call_no"}) | F.data.startswith("target:") | F.data.startswith("reason:")
)
@router.callback_query(Hc.filter(F.act == "who"))
async def stale(query: CallbackQuery, s: AsyncSession, user: User | None) -> None:
    """Ikkinchi bosish ham o'sha chaqiruvni ko'rsatadi, «yuborilmadi» degan taassurot qoldirmaydi."""
    call = user and await s.scalar(
        select(HomeCall)
        .join(Patient)
        .where(Patient.user_id == user.id, HomeCall.status.in_((NEW, TAKEN)))
        .order_by(HomeCall.id.desc())
        .limit(1)
    )
    if call:
        await show(query, f"Chaqiruv № {call.id} yuborilgan. Holati: {STATUS[call.status]}")
        return
    await show(query, f"Bu chaqiruv shakli yopilgan. Yangi chaqiruv uchun «{BTN_HOME}» tugmasini bosing.")


async def receivers(s: AsyncSession) -> list[tuple[int, str]]:
    """Barcha shifokor, hamshira va ro'yxatxona: kim birinchi qabul qilsa, o'sha boradi. Ular bo'lmasa — rahbariyat."""
    online = select(Staff.telegram_id, Staff.role).where(Staff.telegram_id.is_not(None))
    for roles in ((REGISTRAR, DOCTOR, NURSE), (ADMIN,)):
        if found := (await s.execute(online.where(Staff.role.in_(roles)).order_by(Staff.id))).all():
            return [(chat_id, role) for chat_id, role in found]
    return []


# --- Xodim tomoni ------------------------------------------------------------------------------


def staff_text(call: HomeCall) -> str:
    text = (
        f"🏠 <b>Uyga chaqiruv № {call.id}</b> ({TARGETS[call.target]})\n\n"
        f"👤 {escape(call.patient.name)}, {call.patient.birth_date:%d.%m.%Y}\n"
        f"📱 {call.patient.contact}\n💬 {escape(call.reason)}\n🏠 {place(call.address, call.latitude is not None)}\n"
        f"🕒 {call.created_at:%d.%m %H:%M}\n\nHolati: {STATUS[call.status]}"
    )
    return text + (f" ({escape(call.staff.name)})" if call.staff else "")


def staff_rows(call: HomeCall, role: str) -> list:
    on_map = [[("📍 Xaritada ko‘rish", Hc(act="map", id=call.id))]] if call.latitude is not None else []
    if call.status == NEW:
        reject = [[("❌ Rad etish", Hc(act="reject", id=call.id))]] if role in REJECTERS else []
        return [[("🚶 Qabul qilaman", Hc(act="take", id=call.id))], *reject, *on_map]
    if call.status == TAKEN:
        return [[("✔️ Bajarildi", Hc(act="done", id=call.id))], *on_map]
    return []


@router.callback_query(Hc.filter(F.act == "list"), Role(*MEDICS))
async def open_calls(query: CallbackQuery, s: AsyncSession) -> None:
    found = await s.scalars(
        select(HomeCall).where(HomeCall.status.in_((NEW, TAKEN))).order_by(HomeCall.created_at).limit(50)
    )
    buttons = [
        (f"{'🕒' if c.status == NEW else '🚶'} № {c.id} · {c.patient.name} · {c.created_at:%d.%m %H:%M}",
         Hc(act="show", id=c.id))
        for c in found
    ]  # fmt: skip
    text = "Ochiq chaqiruvlar:" if buttons else "Ochiq chaqiruv yo‘q."
    await show(query, text, [*grid(buttons, 1), [("⬅️ Xodimlar menyusi", "staff")]])


@router.callback_query(Hc.filter(F.act == "show"), Role(*MEDICS))
async def show_call(query: CallbackQuery, callback_data: Hc, s: AsyncSession, staff: Staff) -> None:
    call = await s.get(HomeCall, callback_data.id, populate_existing=True)
    if not call:
        await open_calls(query, s)
        return
    await audit(s, query, "call_viewed", call.id)
    await show(query, staff_text(call), [*staff_rows(call, staff.role), [("⬅️ Chaqiruvlar", Hc(act="list"))]])


@router.callback_query(Hc.filter(F.act == "map"), Role(*MEDICS))
async def show_map(query: CallbackQuery, callback_data: Hc, s: AsyncSession) -> None:
    call = await s.get(HomeCall, callback_data.id)
    if call and call.latitude is not None:
        await audit(s, query, "call_viewed", call.id)
        await query.message.answer_location(call.latitude, call.longitude)


CHANGES = {
    "take": ((NEW,), TAKEN, "🚶 Uyga chaqiruvingiz № {id} qabul qilindi. Boradigan xodim: {staff}."),
    "done": ((TAKEN,), DONE, "✔️ Uyga chaqiruvingiz № {id} bajarildi deb belgilandi. Sog‘ bo‘ling!"),
    "reject": (
        (NEW,), REJECTED,
        "❌ Uyga chaqiruvingiz № {id} qabul qilinmadi. Iltimos, ro‘yxatxonaga qo‘ng‘iroq qiling: {phone}",
    ),
}  # fmt: skip


@router.callback_query(Hc.filter(F.act.in_(set(CHANGES))), Role(*MEDICS))
async def change(
    query: CallbackQuery,
    callback_data: Hc,
    s: AsyncSession,
    bot: Bot,
    clinic: Clinic,
    staff: Staff,
    sessions: Sessions,
) -> None:
    if callback_data.act == "reject" and staff.role not in REJECTERS:
        await show_call(query, callback_data, s, staff)
        return
    allowed, new, text = CHANGES[callback_data.act]
    result = await s.execute(
        update(HomeCall)
        .where(HomeCall.id == callback_data.id, HomeCall.status.in_(allowed))
        .values(status=new, staff_id=staff.id)
    )
    await s.commit()
    await show_call(query, callback_data, s, staff)
    if result.rowcount:
        call = await s.get(HomeCall, callback_data.id)
        filled = text.format(id=call.id, staff=escape(staff.name), phone=escape(clinic.phone))
        if not await notify(bot, sessions, call.patient.user_id, filled):
            await query.message.answer(f"⚠️ Bemorga xabar yetmadi, qo‘ng‘iroq qiling: {call.patient.contact}")
