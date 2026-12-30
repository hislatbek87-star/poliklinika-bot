"""Xodimlar menyusi va fon ishlari."""

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendDocument, SendMessage
from sqlalchemy import func, select

from app.jobs import remind_visits, send_broadcasts
from app.models import (
    CANCELLED,
    Appointment,
    Audit,
    Broadcast,
    Feedback,
    HomeCall,
    LabResult,
    Patient,
    StaffRequest,
    User,
)
from app.staffing import approve

from .test_patient import call_home, count


async def staff(person, name, title="Xodim Xodimov"):
    one = await person(name).register(title)
    if "xodimi sifatida" not in one.text:
        assert "Rahbar tasdiqlagach" in one.text
        async with one.env.dispatcher["sessions"]() as s:
            request = await s.scalar(select(StaffRequest.id).where(StaffRequest.telegram_id == one.id))
            assert await approve(s, request)
    await one.say("🗂 Xodimlar menyusi")
    return one


async def test_each_role_sees_its_own_menu(person):
    expected = {
        "admin": 8, "desk": 5, "karimova": 2, "nurse": 1, "lab": 1,
    }  # fmt: skip
    for name, size in expected.items():
        assert len((await staff(person, name)).labels()) == size, name


async def test_visit_life_and_rating(person, sessions):
    anvar = await person("anvar").register()
    await anvar.book("Oilaviy shifokor", "Karimova", "Du 04.01", "10:00", "✅ Yozilish")
    doctor = await staff(person, "karimova")
    await doctor.tap("📋 Navbat", "10:00 · Karimov Anvar")
    assert "+998901112233" in doctor.text
    await doctor.tap("🚪 Keldi")
    assert "Holati: keldi" in doctor.text and "❌ Bekor qilish" not in doctor.labels()
    await doctor.tap("✔️ Qabul tugadi")
    assert "Holati: qabul tugadi" in doctor.text
    assert "baholang" in anvar.text
    admin = await staff(person, "admin")
    message, five = anvar.button("5 ⭐")
    await anvar.tap("5 ⭐")
    await anvar.press(five.callback_data.replace(":5", ":1"), message)  # qayta baholab bo'lmaydi
    assert "Bahoyingiz: 5" in anvar.text
    await anvar.tap("Izoh qo‘shish")
    await anvar.say("Juda <yaxshi>")
    assert "Juda <yaxshi>" in admin.text or "Juda &lt;yaxshi&gt;" in admin.text
    await admin.say("🗂 Xodimlar menyusi")
    await admin.tap("Baholar")
    assert "5.0 (1) — Karimova Nodira" in admin.text
    assert await count(sessions, Feedback) == 1


async def test_doctor_cannot_touch_another_doctors_queue(person, sessions):
    anvar = await person("anvar").register()
    await anvar.book("Oilaviy shifokor", "Karimova", "Du 04.01", "10:00", "✅ Yozilish")
    other = await staff(person, "rahimov")
    async with sessions() as s:
        visit = await s.scalar(select(Appointment))
    for data in (
        f"s:queue:{visit.doctor_id}:",
        f"s:visit:{visit.id}:",
        f"s:done:{visit.id}:",
        f"s:drop_ok:{visit.id}:",
    ):
        await other.press(data)
        assert "Karimov Anvar" not in other.text
    for data in ("s:news:0:", "s:letters:0:", "s:close:1:", "s:lab:0:"):  # roliga berilmagan
        await other.press(data)
        assert len(other.labels()) == 2
    async with sessions() as s:
        assert (await s.scalar(select(Appointment))).status == "booked"


async def test_desk_cancels_a_visit(person, sessions):
    anvar = await person("anvar").register()
    await anvar.book("Pediatr", "Du 04.01", "10:00", "✅ Yozilish")
    desk = await staff(person, "desk")
    await desk.tap("📋 Navbat", "Yusupova", "10:00", "❌ Bekor qilish", "Ha, bekor qilinsin")
    assert "bekor qilingan" in desk.text
    assert "poliklinika tomonidan bekor qilindi" in anvar.text


async def test_doctor_goes_on_leave(person, sessions):
    anvar, laylo = await person("anvar").register(), await person("laylo").register("Aliyeva Laylo")
    await anvar.book("Pediatr", "Se 05.01", "09:00", "✅ Yozilish")
    await laylo.book("Pediatr", "Ch 13.01", "09:00", "✅ Yozilish")
    desk = await staff(person, "desk")
    await desk.tap("Qabulni vaqtincha yopish", "Yusupova")
    await desk.say("ertaga")
    assert "tushunmadim" in desk.text
    await desk.say("05.01.2027 - 12.01.2027")
    assert "yozilganlar: 1" in desk.text
    message, button = desk.button("⛔ Qabulni yopish")
    await desk.tap("⛔ Qabulni yopish")
    assert "Bekor qilingan: 1" in desk.text
    await desk.press(button.callback_data, message)
    assert "Bekor qilingan: 1" in desk.text  # natija ekranda qoldi
    assert "bekor qilindi" in anvar.text and "Talon №" in laylo.text
    await anvar.tap("Boshqa vaqt tanlash")
    assert any("13.01" in label for label in anvar.labels())
    assert not any("05.01" in label or "12.01" in label for label in anvar.labels())
    await desk.say("🗂 Xodimlar menyusi")
    await desk.tap("Qabulni vaqtincha yopish", "Yusupova", "🔓 Ochish")
    await anvar.book("Pediatr")
    assert any("05.01" in label for label in anvar.labels())


async def test_home_call_reaches_the_right_people(person, sessions):
    doctor, other, desk = [await staff(person, n) for n in ("karimova", "rahimov", "desk")]
    anvar = await person("anvar").register()
    await anvar.say("🩺 Mening shifokorim")
    await anvar.tap("Bog‘ishamol", "Bahor")
    await call_home(anvar)
    message, button = anvar.button("✅ Chaqirish")
    await anvar.tap("✅ Chaqirish")
    assert "yuborildi" in anvar.text
    await anvar.press(button.callback_data, message)
    assert "Chaqiruv № 1 yuborilgan" in anvar.text and await count(sessions, HomeCall) == 1
    assert any("Uyga chaqiruv №" in (m.text or "") for m in other.got)  # hammaga boradi
    assert "❌ Rad etish" not in [
        b.text
        for m in other.got
        if m.reply_markup
        for r in getattr(m.reply_markup, "inline_keyboard", [])
        for b in r
    ]
    await other.press("h:reject:1")
    assert "qilinmadi" not in anvar.text
    assert any("Uyga chaqiruv №" in (m.text or "") for m in desk.got)
    assert doctor.got[-1].location
    before = len(doctor.got)
    await doctor.tap("Xaritada ko‘rish")
    assert len(doctor.got) == before + 1 and doctor.got[-1].location
    await doctor.tap("Qabul qilaman")
    assert "Boradigan xodim: Karimova Nodira" in anvar.text
    await desk.tap("Rad etish")  # kech qoldi
    assert any("Holati: 🚶 qabul qilindi" in (m.text or "") for m in desk.got)
    assert "qilinmadi" not in anvar.text
    await call_home(anvar)
    await anvar.tap("✅ Chaqirish")
    assert "chaqiruv № 1 bor" in anvar.text
    await doctor.tap("Bajarildi")
    assert "bajarildi" in anvar.text


async def test_lab_result(person, sessions):
    anvar = await person("anvar").register()
    for name, birth in (("Karimova Zilola", "06.11.2020"), ("Karimov Bobur", "06.11.1950")):
        await anvar.say("👤 Shaxsiy kabinet")
        await anvar.tap("Yaqinlarim", "Yaqinimni qo‘shish")
        await anvar.say(name)
        await anvar.say(birth)
    lab = await staff(person, "lab")
    await lab.tap("Tahlil natijasini yuborish")
    await lab.say("90 999 99 99")
    assert "ro‘yxatdan o‘tmagan" in lab.text
    await lab.say("90 111 22 33")
    assert any("Zilola" in label and "farzandi" in label for label in lab.labels())
    assert not any("Bobur" in label for label in lab.labels())  # kattalar o'zi ro'yxatdan o'tadi
    async with sessions() as s:
        hidden = await s.scalar(select(Patient.id).where(Patient.name == "Karimov Bobur"))
    await lab.press(f"s:lab_for:{hidden}:")  # soxta tugma
    assert "telefon raqamini yozing" in lab.text and "Bobur" not in lab.text
    await lab.say("90 111 22 33")
    await lab.tap("Karimov Anvar")
    await lab.send_pdf(name="rasm.jpg", mime="image/jpeg")
    assert "PDF fayl kerak" in lab.text
    await lab.send_pdf()
    assert "qon tahlili" in lab.text and "25.03.1980" in lab.text
    message, button = lab.button("Bemorga yuborish")
    await lab.tap("Bemorga yuborish")
    await lab.press(button.callback_data, message)
    assert "kabinetiga qo‘shildi" in lab.text and await count(sessions, LabResult) == 1
    assert anvar.text == "🧪 Tahlil natijasi tayyor."  # xabarda tahlil nomi yo'q
    await anvar.tap("Yuklab olish")
    assert anvar.env.calls.last(SendDocument).document == "PDF-1"
    await anvar.say("🧪 Tahlil natijalari")
    assert any("qon tahlili" in label for label in anvar.labels())
    async with sessions() as s:
        assert {"lab_search", "result_sent", "result_opened"} <= set(await s.scalars(select(Audit.action)))


async def test_broadcast_counts_and_resumes(person, sessions, clinic, bot_env, monkeypatch):
    anvar, laylo = await person("anvar").register(), await person("laylo").register("Aliyeva Laylo")
    admin = await staff(person, "admin")
    await admin.tap("E’lon yuborish")
    await admin.say("Ertaga <emlash> kuni")
    assert "3</b> kishiga" in admin.text or "3 kishiga" in admin.text
    await admin.tap("📣 Yuborish")
    real = bot_env.bot.send_message

    async def blocked(chat_id, text, **kwargs):
        if chat_id == laylo.id:
            raise TelegramForbiddenError(
                SendMessage(chat_id=chat_id, text=text), "bot was blocked by the user"
            )
        return await real(chat_id, text, **kwargs)

    monkeypatch.setattr(bot_env.bot, "send_message", blocked)
    assert await send_broadcasts(bot_env.bot, sessions, clinic) == 3
    assert await send_broadcasts(bot_env.bot, sessions, clinic) == 0
    assert "emlash" in anvar.text and "Yetdi: 2, yetmadi: 1" in admin.text
    async with sessions() as s:
        assert not (await s.get(User, laylo.id)).reachable
        s.add(Broadcast(body="Ikkinchi", created_by=admin.id, created_at=(await s.get(Broadcast, 1)).created_at,
                        last_user_id=anvar.id))  # fmt: skip
        await s.commit()
    await send_broadcasts(bot_env.bot, sessions, clinic)  # to'xtagan joyidan
    assert "Ikkinchi" not in anvar.text


async def test_cancelled_visit_is_not_reminded(person, sessions, clinic, bot_env, time):
    anvar = await person("anvar").register()
    await anvar.book(
        "Pediatr", "Du 04.01", "10:00", "✅ Yozilish", "Qabulni bekor qilish", "Ha, bekor qilinsin"
    )
    time.go(hours=1)
    assert await remind_visits(bot_env.bot, sessions, clinic) == 0
    async with sessions() as s:
        assert await s.scalar(select(func.count()).where(Appointment.status == CANCELLED)) == 1


@pytest.mark.expects_error
async def test_error_reply_hides_patient_data(person, monkeypatch, caplog):
    anvar = await person("anvar").register()

    async def broken(*_args):
        raise RuntimeError("Karimov Anvar +998901112233")

    monkeypatch.setattr("app.handlers.cabinet.own_patients", broken)
    await anvar.say("👤 Shaxsiy kabinet")
    assert "Nosozlik" in anvar.text
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("app")]
    assert any("RuntimeError" in line for line in ours) and not any("Karimov" in line for line in ours)
