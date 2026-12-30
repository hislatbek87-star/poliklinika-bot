"""Bemor botda nima ko'radi."""

import pytest
from aiogram.methods import SendDocument, SendLocation
from sqlalchemy import func, select, update

from app.handlers.staff import Lab
from app.jobs import remind_prevention, remind_visits
from app.models import Appointment, Feedback, HomeCall, LabResult, Patient, User


async def count(sessions, model):
    async with sessions() as s:
        return await s.scalar(select(func.count()).select_from(model))


async def test_registration_needs_own_verified_phone(person, sessions):
    anvar = person("anvar")
    await anvar.say("📅 Shifokor qabuliga yozilish")  # ro'yxatdan o'tmagan
    assert "rozimisiz" in anvar.text
    await anvar.tap("Roziman")
    await anvar.say("+998901112233")  # qo'lda yozilgan
    assert "tugmasini bosing" in anvar.text
    await anvar.share_phone(owner=999)  # birovning kontakti
    assert "o‘zingizning" in anvar.text
    assert await count(sessions, User) == 0
    await anvar.share_phone()
    await anvar.say("Anvar")
    assert "Familiya va ism kerak" in anvar.text
    await anvar.say("Karimov Anvar")
    await anvar.say("40.40.1980")
    assert "tushunmadim" in anvar.text
    await anvar.say("25.03.2080")
    assert "to‘g‘ri kelmaydi" in anvar.text
    await anvar.say("25.03.1980")
    assert "Ro‘yxatdan o‘tdingiz" in anvar.text and "xodimi" not in anvar.text
    await anvar.say("/start")
    assert "bo‘limni tanlang" in anvar.text
    assert await count(sessions, Patient) == 1


async def test_book_reminder_confirm_and_cancel(person, sessions, time, clinic, bot_env):
    anvar = await person("anvar").register()
    await anvar.book("Oilaviy shifokor", "Karimova", "Se 05.01", "09:15")
    assert "Tekshiring" in anvar.text and "Karimov Anvar" in anvar.text
    message, button = anvar.button("✅ Yozilish")
    await anvar.tap("✅ Yozilish")
    first = anvar.text
    assert "Talon №" in first and "12-xona" in first and "soat 09:15" in first
    await anvar.press(button.callback_data, message)  # ikkinchi bosish
    assert anvar.text == first and await count(sessions, Appointment) == 1

    assert await remind_visits(bot_env.bot, sessions, clinic) == 0
    time.go(days=1, minutes=-10)  # 05.01 07:20, 2 soatdan kam qoldi
    assert await remind_visits(bot_env.bot, sessions, clinic) == 1
    assert await remind_visits(bot_env.bot, sessions, clinic) == 0
    assert "Kelasizmi?" in anvar.text
    await anvar.tap("Ha, boraman")
    assert "tasdiqlangan" in anvar.text
    await anvar.tap("Qabulni bekor qilish", "Ha, bekor qilinsin")
    assert "bekor qilindi" in anvar.text
    await anvar.tap("Boshqa vaqtga yozilish", "Se 05.01")
    assert "09:15" in anvar.labels()  # vaqt yana bo'sh


async def test_late_booking_gets_no_instant_reminder(person, sessions, clinic, bot_env):
    anvar = await person("anvar").register()
    await anvar.book("Pediatr", "Du 04.01", "08:30", "✅ Yozilish")
    assert "Talon №" in anvar.text and "eslataman" not in anvar.text
    assert await remind_visits(bot_env.bot, sessions, clinic) == 0


async def test_two_people_one_slot(person, sessions):
    anvar, laylo = await person("anvar").register(), await person("laylo").register("Aliyeva Laylo")
    for one in (anvar, laylo):
        await one.book("Pediatr", "Se 05.01", "09:00")
    await anvar.tap("✅ Yozilish")
    await laylo.tap("✅ Yozilish")
    assert "Talon №" in anvar.text
    assert "band bo‘lib qoldi" in laylo.text and "Band: 09:00" in laylo.text
    assert "09:00" not in laylo.labels() and "09:15" in laylo.labels()


async def test_nobody_reaches_others_records(person, sessions, time):
    anvar, laylo = await person("anvar").register(), await person("laylo").register("Aliyeva Laylo")
    await anvar.book("Pediatr", "Se 05.01", "09:00", "✅ Yozilish")
    async with sessions() as s:
        visit = await s.scalar(select(Appointment))
        patient = await s.scalar(select(Patient).where(Patient.user_id == anvar.id))
        s.add(LabResult(patient_id=patient.id, title="Qon", file_id="SECRET", created_at=time.now))
        await s.commit()
    await laylo.say("/menu")
    await laylo.say("👤 Shaxsiy kabinet")
    for data in (
        f"a:show:{visit.id}", f"a:cancel_ok:{visit.id}", f"a:come:{visit.id}", "r:get:1",
        f"p:show:{patient.id}", f"p:del_ok:{patient.id}", f"p:plan:{patient.id}", f"f:rate:{visit.id}:1",
        "staff", "s:queue:0:", f"s:visit:{visit.id}:", f"s:drop_ok:{visit.id}:", "s:letters:0:", "s:news:0:",
        "s:lab:0:", "s:desk:0:", f"s:desk_for:{patient.id}:", "d:spec:0::0", "d:ok:1:202701051000:0", "s:close:1:", "h:list:0", "h:take:1",
    ):  # fmt: skip
        await laylo.press(data)
        assert "Karimov" not in laylo.text and "Xodim" not in laylo.text, data
    assert laylo.env.calls.count(SendDocument) == 0
    async with sessions() as s:
        assert (await s.scalar(select(Appointment))).status == "booked"
        assert await s.scalar(select(func.count()).select_from(Patient)) == 2


async def test_relatives_and_vaccination(person, sessions, clinic, bot_env, time):
    anvar = await person("anvar").register()
    await anvar.say("👤 Shaxsiy kabinet")
    await anvar.tap("Yaqinlarim", "Yaqinimni qo‘shish")
    await anvar.say("Karimova Zilola")
    await anvar.say("06.11.2026")
    assert any("Karimova Zilola" in label for label in anvar.labels())
    await anvar.say("💉 Emlash va skrining jadvali")
    await anvar.tap("Karimova Zilola")
    assert "👉 06.01.2027" in anvar.text and "KPK-1" in anvar.text
    await anvar.tap("Orqaga", "Karimov Anvar")
    assert "skrining" in anvar.text

    assert await remind_prevention(bot_env.bot, sessions, clinic) == 0  # ertalab 07:30, erta
    time.go(hours=3)
    assert await remind_prevention(bot_env.bot, sessions, clinic) == 1
    assert await remind_prevention(bot_env.bot, sessions, clinic) == 0
    assert "Penta-1" in anvar.text

    await anvar.book("Pediatr", "Se 05.01", "09:00", "Karimova Zilola", "✅ Yozilish")
    assert "Karimova Zilola" in anvar.text
    await anvar.say("👤 Shaxsiy kabinet")
    await anvar.tap("Yaqinlarim", "Karimova Zilola", "Ro‘yxatdan o‘chirish", "Ha, o‘chirilsin")
    assert await count(sessions, Appointment) == 0 and await count(sessions, Patient) == 1


async def test_reminders_can_be_switched_off(person, sessions, clinic, bot_env, time):
    anvar = await person("anvar").register(birth="06.01.1980")
    await anvar.say("💉 Emlash va skrining jadvali")
    await anvar.tap("Eslatmalarni o‘chirish")
    assert "🔔 Eslatmalarni yoqish" in anvar.labels()
    time.go(hours=3)
    assert await remind_prevention(bot_env.bot, sessions, clinic) == 0


async def test_my_doctor_open_to_everyone(person, sessions):
    guest = person("laylo")
    await guest.say("🩺 Mening shifokorim")
    await guest.tap("Istiqbol", "Yangi hayot")
    assert "Rahimov Jasur" in guest.text and "Qodirova Dilnoza" in guest.text and "14-xona" in guest.text
    assert "📅 Qabuliga yozilish" not in guest.labels()
    await guest.say("📍 Manzil va aloqa")
    assert guest.env.calls.count(SendLocation) == 1

    anvar = await person("anvar").register()
    await anvar.say("🩺 Mening shifokorim")
    await anvar.tap("Bog‘ishamol", "Bahor")
    await anvar.say("🩺 Mening shifokorim")  # eslab qolingan
    await anvar.tap("Qabuliga yozilish")
    assert "Karimova Nodira" in anvar.text and "Qaysi kun qulay?" in anvar.text


async def call_home(one):
    await one.say("🏠 Shifokorni uyga chaqirish")
    await one.tap("Oilaviy shifokor", "Harorat")
    await one.send_location()
    await one.say("5-xonadon <3")


async def test_home_call_without_staff_is_honest(person, sessions, caplog):
    anvar = await person("anvar").register()
    await call_home(anvar)
    await anvar.tap("✅ Chaqirish")
    assert "yetib bormadi" in anvar.text and "+998 00 000 00 00" in anvar.text
    assert await count(sessions, HomeCall) == 1
    assert [r.levelname for r in caplog.records if "reached nobody" in r.getMessage()] == ["ERROR"]
    caplog.clear()


async def test_home_call_address_can_be_typed_or_only_pinned(person):
    anvar = await person("anvar").register()
    await anvar.say("🏠 Shifokorni uyga chaqirish")
    await anvar.tap("Oilaviy shifokor", "Harorat")
    await anvar.say("uy")
    assert "to‘liqroq yozing" in anvar.text
    await anvar.say("Bahor ko‘chasi, 12-uy")
    assert "Bahor ko‘chasi, 12-uy" in anvar.text and "xaritadagi" not in anvar.text
    await anvar.tap("Kerak emas")
    await anvar.say("🏠 Shifokorni uyga chaqirish")
    await anvar.tap("Patronaj hamshira", "Harakatlanish")
    await anvar.send_location()
    await anvar.say("Yozish shart emas")
    assert "🏠 📍 xaritadagi joylashuv" in anvar.text and "Tekshiring" in anvar.text


async def test_menu_button_leaves_a_form(person, sessions):
    anvar = await person("anvar").register()
    await anvar.say("🏠 Shifokorni uyga chaqirish")
    await anvar.tap("Oilaviy shifokor")
    await anvar.say("👤 Shaxsiy kabinet")  # shikoyat matni deb qabul qilinmasin
    assert "Karimov Anvar" in anvar.text
    await anvar.say("shunchaki matn")
    assert "tugmalardan birini" in anvar.text
    await anvar.say("✍️ Taklif va murojaat")
    await anvar.say("/help")
    assert "Botdan foydalanish" in anvar.text
    await anvar.say("Navbat <b>tez</b> yurdi")
    assert "qabul qilindi" in anvar.text and await count(sessions, Feedback) == 1


async def test_delete_me(person, sessions):
    anvar = await person("anvar").register()
    await anvar.book("Pediatr", "Se 05.01", "09:00", "✅ Yozilish")
    await anvar.say("/delete_me")
    await anvar.tap("Ha, o‘chirilsin")
    for model in (User, Patient, Appointment):
        assert await count(sessions, model) == 0
    await anvar.say("/menu")
    assert "rozimisiz" in anvar.text


async def test_phone_moved_to_another_person(person, sessions):
    anvar = await person("anvar").register()
    laylo = person("laylo")
    laylo.phone = anvar.phone
    await laylo.register("Aliyeva Laylo")
    async with sessions() as s:
        assert (await s.get(User, anvar.id)).phone is None
        assert (await s.get(User, laylo.id)).phone == "+" + anvar.phone


async def test_unreachable_user_returns(person, sessions):
    anvar = await person("anvar").register()
    async with sessions() as s:
        await s.execute(update(User).values(reachable=False))
        await s.commit()
    await anvar.say("/menu")
    async with sessions() as s:
        assert (await s.get(User, anvar.id)).reachable


@pytest.mark.parametrize(
    "data", ["b:times:1:bad:0", "b:ok:999:202701050900:1", "b:docs:999::0", "zzz", "a:show:77"]
)
async def test_strange_buttons_do_not_break(person, data):
    anvar = await person("anvar").register()
    await anvar.press(data)
    assert "Nosozlik" not in anvar.text


def test_states_are_distinct():
    assert Lab.phone.state == "Lab:phone"
