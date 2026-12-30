"""Ro'yxatdan o'tish, bosh menyu, maxfiylik."""

from datetime import datetime
from html import escape as quote

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import clock
from ..access import Registered, attach_patient, own_patients
from ..clinic import Clinic
from ..models import SELF, Staff, User
from ..staffing import link_or_request
from ..ui import main_menu, show
from ..util import age_on, clean_name, normalize_phone, parse_date

router = Router()


class Reg(StatesGroup):
    phone = State()
    name = State()
    birth = State()


ASK_PHONE = (
    "📱 Telefon raqamingizni tasdiqlang: pastdagi <b>«Raqamimni yuborish»</b> tugmasini bosing.\n\n"
    "Raqamni qo‘lda yozish shart emas."
)
ASK_NAME = "Familiya va ismingizni yozing.\nMasalan: <i>Karimov Anvar</i>"
ASK_BIRTH = "Tug‘ilgan sanangizni yozing: kun.oy.yil\nMasalan: <i>25.03.1980</i>"
PHONE_KB = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="📱 Raqamimni yuborish", request_contact=True)]], resize_keyboard=True
)


def privacy_text(clinic: Clinic) -> str:
    return (
        "🔒 <b>Shaxsiy ma’lumotlar</b>\n\n"
        "Bot saqlaydi: telefon raqamingiz, ism va tug‘ilgan sana (o‘zingiz va qo‘shgan yaqinlaringiz), "
        "mahalla va ko‘cha, qabullar, uyga chaqiruvlar, tahlil natijalari va murojaatlaringiz.\n\n"
        "Ular faqat poliklinika xizmati uchun ishlatiladi va faqat vakolatli xodimlarga ko‘rinadi. "
        "Tahlil natijasini botda faqat raqamini tasdiqlagan egasi ochadi. "
        "Xabarlar Telegram orqali uzatiladi.\n\n"
        "Botdagi ma’lumotlarni istalgan payt o‘chirishingiz mumkin: /delete_me\n"
        f"Savollar uchun: {quote(clinic.phone)}"
    )


async def begin(event: Message | CallbackQuery, clinic: Clinic) -> None:
    await show(
        event,
        f"Assalomu alaykum! Bu <b>{quote(clinic.name)}</b> boti.\n\n"
        "Bu yerda shifokor qabuliga yozilasiz, uyga shifokor chaqirasiz va tahlil natijangizni olasiz.\n\n"
        "Buning uchun telefon raqamingiz, ismingiz va tug‘ilgan sanangiz kerak. "
        "Ularni saqlashimizga rozimisiz? Batafsil: /privacy",
        [[("✅ Roziman, boshlash", "consent")]],
    )


@router.message(CommandStart())
@router.message(Command("menu", "cancel"))
async def start(
    message: Message, state: FSMContext, clinic: Clinic, user: User | None, staff: Staff | None
) -> None:
    await state.clear()
    if user is None:
        await begin(message, clinic)
        return
    await message.answer("Kerakli bo‘limni tanlang 👇", reply_markup=main_menu(staff))


@router.message(Command("help"))
async def help_(message: Message, clinic: Clinic) -> None:
    await message.answer(
        "<b>Botdan foydalanish</b>\n\n"
        "Pastdagi tugmalardan keraklisini bosing. Tugmalar ko‘rinmasa, /menu ni yuboring.\n"
        "Boshlangan ishni to‘xtatish: /cancel\n"
        "Shaxsiy ma’lumotlar haqida: /privacy\n\n"
        f"Ro‘yxatxona: {quote(clinic.phone)}\n"
        f"🚑 Hayotga xavf bo‘lsa, darhol <b>{quote(clinic.emergency)}</b> ga qo‘ng‘iroq qiling."
    )


@router.message(Command("privacy"))
async def privacy(message: Message, clinic: Clinic) -> None:
    await message.answer(privacy_text(clinic))


@router.message(Command("delete_me"), Registered())
@router.callback_query(F.data == "delete_me", Registered())
async def delete_ask(event: Message | CallbackQuery) -> None:
    await show(
        event,
        "Botdagi barcha ma’lumotlaringiz o‘chiriladi: yaqinlaringiz, qabullar, chaqiruvlar va tahlil "
        "natijalari. Kelgusi qabullar bekor bo‘ladi. <b>Buni ortga qaytarib bo‘lmaydi.</b>\n\n"
        "Poliklinikadagi tibbiy kartangiz o‘zgarmaydi.",
        [[("🗑 Ha, o‘chirilsin", "delete_me_yes")], [("⬅️ Yo‘q, qolsin", "cabinet")]],
    )


@router.callback_query(F.data == "delete_me_yes", Registered())
async def delete_do(query: CallbackQuery, s: AsyncSession, state: FSMContext, user: User) -> None:
    await state.clear()
    await s.execute(update(Staff).where(Staff.telegram_id == user.id).values(telegram_id=None))
    await s.execute(delete(User).where(User.id == user.id))
    await s.commit()
    await show(query, "Ma’lumotlaringiz o‘chirildi. Qayta foydalanish uchun /start ni yuboring.")


@router.callback_query(F.data == "consent")
async def consent(query: CallbackQuery, state: FSMContext, user: User | None, staff: Staff | None) -> None:
    if user:
        await query.message.answer("Siz ro‘yxatdan o‘tgansiz.", reply_markup=main_menu(staff))
        return
    await state.set_state(Reg.phone)
    await state.set_data({"consent_at": clock.now().isoformat()})
    await query.message.answer(ASK_PHONE, reply_markup=PHONE_KB)


@router.message(Reg.phone)
async def got_phone(message: Message, state: FSMContext) -> None:
    contact = message.contact
    phone = normalize_phone(contact.phone_number) if contact else None
    if not contact or contact.user_id != message.from_user.id or not phone:
        await message.answer(
            "Bu o‘zingizning tasdiqlangan raqamingiz emas.\n\n" + ASK_PHONE if contact else ASK_PHONE,
            reply_markup=PHONE_KB,
        )
        return
    await state.update_data(phone=phone)
    await state.set_state(Reg.name)
    await message.answer("✅ Raqam tasdiqlandi.\n\n" + ASK_NAME, reply_markup=ReplyKeyboardRemove())


@router.message(Reg.name)
async def got_name(message: Message, state: FSMContext) -> None:
    name = clean_name(message.text or "")
    if not name:
        await message.answer("Familiya va ism kerak, faqat harflar bilan.\n" + ASK_NAME)
        return
    await state.update_data(name=name)
    await state.set_state(Reg.birth)
    await message.answer(ASK_BIRTH)


def birth_error(text: str | None) -> str | None:
    """Sana to'g'ri bo'lsa None."""
    day = parse_date(text or "")
    if day is None:
        return "Sanani tushunmadim. Kun.oy.yil ko‘rinishida yozing, masalan: <i>25.03.1980</i>"
    if day > clock.today() or age_on(day, clock.today()) > 120:
        return "Bu sana to‘g‘ri kelmaydi. Tekshirib, qayta yozing. Masalan: <i>25.03.1980</i>"
    return None


@router.message(Reg.birth)
async def got_birth(message: Message, state: FSMContext, s: AsyncSession) -> None:
    if error := birth_error(message.text):
        await message.answer(error)
        return
    data, me = await state.get_data(), message.from_user.id
    # Raqam boshqa odamga o'tgan bo'lishi mumkin: eski akkaunt bu raqam bilan topilmasin.
    await s.execute(update(User).where(User.phone == data["phone"]).values(phone=None))
    await s.execute(update(Staff).where(Staff.telegram_id == me).values(telegram_id=None))
    staff = await s.scalar(select(Staff).where(Staff.phone == data["phone"]))
    if staff:  # raqam yangi akkauntda tasdiqlandi: eskisi huquqini darhol yo'qotadi
        staff.telegram_id = None
    user = await s.merge(
        User(id=me, phone=data["phone"], consent_at=datetime.fromisoformat(data["consent_at"]))
    )
    await s.flush()
    known = bool(staff) and await link_or_request(s, staff, me, again=True)
    linked = False
    if not await own_patients(s, user):
        linked = await attach_patient(s, user, data["name"], parse_date(message.text), SELF)
    await s.commit()
    await state.clear()
    text = "✅ Ro‘yxatdan o‘tdingiz. Endi kerakli bo‘limni tanlang 👇"
    if linked:
        text += "\n\nRo‘yxatxona yozgan qabulingiz «Shaxsiy kabinet» → «Mening qabullarim» da."
    if known:
        text += "\n\nSiz poliklinika xodimi sifatida tanildingiz: «Xodimlar menyusi» ochildi."
    elif staff:
        text += "\n\nRaqamingiz xodimlar ro‘yxatida bor. Rahbar tasdiqlagach, «Xodimlar menyusi» ochiladi."
    await message.answer(text, reply_markup=main_menu(staff if known else None))
