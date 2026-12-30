"""Ro'yxatxona bemorni yozadi."""

from sqlalchemy import select

from app.jobs import remind_visits
from app.models import Appointment, Audit, Patient

from .test_patient import count
from .test_staff import staff

SLOT = ("Pediatr", "Se 05.01", "09:00")


async def write_new(desk, phone="90 777 88 99", name="Olimova Hafiza", birth="01.02.1950"):
    await desk.say("🗂 Xodimlar menyusi")
    await desk.tap("Bemorni yozish")
    if phone:
        await desk.say(phone)
    else:
        await desk.tap("Telefoni yo‘q")
    await desk.say(name)
    await desk.say(birth)


async def test_patient_without_telegram(person, sessions, clinic, bot_env, time):
    desk = await staff(person, "desk")
    await write_new(desk)
    await desk.tap(*SLOT)
    assert "Olimova Hafiza, 01.02.1950" in desk.text and "+998907778899" in desk.text
    assert await count(sessions, Patient) == 1  # hali saqlanmagan: faqat xodimning o'zi
    message, button = desk.button("✅ Yozish")
    await desk.tap("✅ Yozish")
    assert "Talon №" in desk.text and "o‘zingiz ayting" in desk.text
    await desk.press(button.callback_data, message)
    assert "Talon №" in desk.text and await count(sessions, Appointment) == 1

    anvar = await person("anvar").register()  # o'sha vaqt bemorlarga ham band
    await anvar.book("Pediatr", "Se 05.01")
    assert "Band: 09:00" in anvar.text and "09:00" not in anvar.labels()

    time.go(days=1)
    assert await remind_visits(bot_env.bot, sessions, clinic) == 0
    await desk.say("🗂 Xodimlar menyusi")
    await desk.tap("📋 Navbat", "Yusupova", "Olimova")
    assert "Botda yo‘q" in desk.text and "+998907778899" in desk.text
    await desk.tap("❌ Bekor qilish", "Ha, bekor qilinsin")
    assert "qo‘ng‘iroq qiling: +998907778899" in desk.text
    async with sessions() as s:
        assert "desk_booked" in set(await s.scalars(select(Audit.action)))


async def test_registered_patient_gets_the_ticket(person, sessions):
    anvar, desk = await person("anvar").register(), await staff(person, "desk")
    await desk.tap("Bemorni yozish")
    await desk.say("90 111 22 33")
    await desk.tap("Karimov Anvar", *SLOT, "✅ Yozish")
    assert "botda ham yuborildi" in desk.text
    assert "Ro‘yxatxona sizni qabulga yozdi" in anvar.text and "Talon №" in anvar.text
    await anvar.tap("Qabulni bekor qilish", "Ha, bekor qilinsin")
    assert "Qabul bekor qilindi" in anvar.text


async def test_slot_lost_to_a_patient_keeps_the_form(person, sessions):
    anvar, desk = await person("anvar").register(), await staff(person, "desk")
    await write_new(desk)
    await desk.tap(*SLOT)
    await anvar.book(*SLOT, "✅ Yozilish")
    await desk.tap("✅ Yozish")
    assert "band bo‘lib qoldi" in desk.text
    assert await count(sessions, Patient) == 2  # bemor qabulsiz saqlanib qolmadi
    await desk.tap("09:15", "✅ Yozish")
    assert "Olimova Hafiza" in desk.text and "soat 09:15" in desk.text


async def test_many_walk_ins_do_not_limit_each_other(person, sessions):
    desk = await staff(person, "desk")
    for n, letter in enumerate("ABCDEF"):  # chegara 5, lekin bular boshqa-boshqa odam
        await write_new(desk, phone=None, name=f"Bemorov {letter}li")
        await desk.tap(
            "Pediatr", "Se 05.01", f"09:{n * 15:02}" if n < 4 else f"10:{(n - 4) * 15:02}", "✅ Yozish"
        )
        assert "Talon №" in desk.text
    assert await count(sessions, Appointment) == 6


async def test_same_doctor_twice_is_refused(person):
    desk = await staff(person, "desk")
    await write_new(desk)
    await desk.tap(*SLOT, "✅ Yozish", "Yana bemor yozish")
    await desk.say("90 777 88 99")
    await desk.tap("Olimova Hafiza", "Pediatr", "Se 05.01", "10:00", "✅ Yozish")
    assert "allaqachon yozilgan" in desk.text


async def test_visits_follow_the_patient_into_the_bot(person, sessions, clinic, bot_env, time):
    desk = await staff(person, "desk")
    phone = "90 111 22 33"
    await write_new(desk, phone, "Karimov Anvar Olimovich", "25.03.1980")
    await desk.tap(*SLOT, "✅ Yozish", "Yana bemor yozish")
    await desk.say(phone)
    await desk.tap("Boshqa bemor")
    await desk.say("Karimov Bobur")  # o'sha telefon, boshqa odam
    await desk.say("25.03.1950")
    await desk.tap("Pediatr", "Se 05.01", "10:00", "✅ Yozish")

    anvar = await person("anvar").register("Karimov Anvar", "25.03.1980")
    assert "Ro‘yxatxona yozgan qabulingiz" in anvar.text
    await anvar.say("👤 Shaxsiy kabinet")
    await anvar.tap("Mening qabullarim")
    assert any("05.01 09:00" in label for label in anvar.labels())
    assert not any("Bobur" in label for label in anvar.labels())
    time.go(days=1)
    assert await remind_visits(bot_env.bot, sessions, clinic) == 1
    assert "Kelasizmi?" in anvar.text


async def test_same_phone_other_birth_date_is_not_linked(person, sessions):
    desk = await staff(person, "desk")
    await write_new(desk, "90 111 22 33", "Karimov Anvar", "25.03.1950")
    await desk.tap(*SLOT, "✅ Yozish")
    anvar = await person("anvar").register("Karimov Anvar", "25.03.1980")
    assert "Ro‘yxatxona yozgan" not in anvar.text
    await anvar.say("👤 Shaxsiy kabinet")
    await anvar.tap("Mening qabullarim")
    assert "yozilgan qabulingiz yo‘q" in anvar.text


async def test_old_desk_buttons_start_over(person):
    desk = await staff(person, "desk")
    for data in ("d:times:3:20270105:0", "d:who:3:202701050900:0", "s:desk_for:1:", "s:desk_new:0:"):
        await desk.press(data)
        assert "telefon raqamini yozing" in desk.text, data
        await desk.say("/menu")
