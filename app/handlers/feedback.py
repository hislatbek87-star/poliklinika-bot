"""Qabulni baholash va rahbariyatga murojaat."""

from datetime import timedelta
from html import escape

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import clock
from ..access import Registered
from ..models import ADMIN, DONE, Appointment, Feedback, Patient, Sessions, Staff, User
from ..ui import BTN_FEEDBACK, NOT_MENU, Fb, notify, show

router = Router()
DAY_LIMIT = 5  # bitta foydalanuvchining 24 soatdagi murojaatlari
router.message.filter(Registered())
router.callback_query.filter(Registered())


class Write(StatesGroup):
    letter = State()
    comment = State()


def rating_rows(appointment_id: int) -> list:
    return [[(f"{n} ⭐", Fb(act="rate", id=appointment_id, rating=n)) for n in range(1, 6)]]


async def tell_admins(s: AsyncSession, bot: Bot, sessions: Sessions, text: str) -> None:
    for chat_id in list(
        await s.scalars(select(Staff.telegram_id).where(Staff.role == ADMIN, Staff.telegram_id.is_not(None)))
    ):
        await notify(bot, sessions, chat_id, text)


@router.callback_query(Fb.filter(F.act == "rate"))
async def rate(
    query: CallbackQuery, callback_data: Fb, state: FSMContext, s: AsyncSession, user: User
) -> None:
    a = await s.scalar(
        select(Appointment)
        .join(Patient)
        .where(Appointment.id == callback_data.id, Patient.user_id == user.id, Appointment.status == DONE)
    )
    if not a or not 1 <= callback_data.rating <= 5:
        await show(query, "Bu qabulni baholab bo‘lmaydi.")
        return
    found = await s.scalar(select(Feedback).where(Feedback.appointment_id == a.id))
    if found is None:
        found = Feedback(
            user_id=user.id, appointment_id=a.id, doctor_id=a.doctor_id,
            rating=callback_data.rating, created_at=clock.now(),
        )  # fmt: skip
        s.add(found)
        await s.commit()
    await show(
        query, f"Rahmat! Bahoyingiz: {found.rating} ⭐",
        [[("✍️ Izoh qo‘shish", Fb(act="comment", id=found.id))]] if not found.comment else None,
    )  # fmt: skip


@router.callback_query(Fb.filter(F.act == "comment"))
async def ask_comment(query: CallbackQuery, callback_data: Fb, state: FSMContext) -> None:
    await state.set_state(Write.comment)
    await state.set_data({"feedback": callback_data.id})
    await query.message.answer("Izohingizni bitta xabarda yozing. To‘xtatish: /cancel")


@router.message(Write.comment, NOT_MENU)
async def got_comment(
    message: Message, state: FSMContext, s: AsyncSession, bot: Bot, user: User, sessions: Sessions
) -> None:
    if not message.text or len(message.text) > 2000:
        await message.answer("Izohni matn bilan, 2000 belgigacha yozing.")
        return
    feedback_id = (await state.get_data())["feedback"]
    await state.clear()
    found = await s.scalar(select(Feedback).where(Feedback.id == feedback_id, Feedback.user_id == user.id))
    if not found:
        await message.answer("Baho topilmadi.")
        return
    if found.comment:
        await message.answer("Bu qabulga izohingiz allaqachon saqlangan.")
        return
    found.comment = message.text
    await s.commit()
    await message.answer("Rahmat, izohingiz saqlandi. Uni rahbariyat o‘qiydi.")
    doctor = escape(found.doctor.name) if found.doctor else "—"
    await tell_admins(s, bot, sessions, f"⭐ {found.rating} · {doctor}\n\n{escape(message.text)}")


@router.message(F.text == BTN_FEEDBACK)
async def begin(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(Write.letter)
    await message.answer(
        "Taklif yoki shikoyatingizni bitta xabarda yozing. U to‘g‘ridan-to‘g‘ri rahbariyatga boradi, "
        "javob berishlari uchun telefon raqamingiz ham qo‘shiladi.\n\nTo‘xtatish: /cancel"
    )


@router.message(Write.letter, NOT_MENU)
async def got_letter(
    message: Message, state: FSMContext, s: AsyncSession, bot: Bot, user: User, sessions: Sessions
) -> None:
    if not message.text or len(message.text) > 2000:
        await message.answer("Murojaatni matn bilan, 2000 belgigacha yozing.")
        return
    await state.clear()
    recent = await s.scalar(
        select(func.count())
        .select_from(Feedback)
        .where(
            Feedback.user_id == user.id,
            Feedback.appointment_id.is_(None),
            Feedback.created_at > clock.now() - timedelta(days=1),
        )
    )
    if recent >= DAY_LIMIT:
        await message.answer(
            "Bugungi murojaatlaringiz soni tugadi. Ertaga yozing yoki ro‘yxatxonaga qo‘ng‘iroq qiling."
        )
        return
    letter = Feedback(user_id=user.id, comment=message.text, created_at=clock.now())
    s.add(letter)
    await s.commit()
    await message.answer(f"✅ Murojaatingiz № {letter.id} qabul qilindi.")
    await tell_admins(
        s, bot, sessions, f"✍️ <b>Murojaat № {letter.id}</b>\n📱 {user.phone or '—'}\n\n{escape(message.text)}"
    )
