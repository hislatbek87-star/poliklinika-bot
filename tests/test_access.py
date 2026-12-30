"""Xodimni rahbar tasdiqlashi, e'longa ikkinchi rahbar roziligi, ko'rishlar jurnali."""

from sqlalchemy import select, update

from app.clinic import sync_clinic
from app.jobs import announce_requests, send_broadcasts
from app.models import Audit, Broadcast, BroadcastDraft, Staff, StaffRequest, User

from .test_patient import count
from .test_staff import staff


async def linked(sessions, code):
    async with sessions() as s:
        return await s.scalar(select(Staff.telegram_id).where(Staff.code == code))


async def test_admin_lets_staff_in(person, sessions, clinic, bot_env):
    nurse = await person("nurse").register("Aliyeva Zulfiya")
    assert "Rahbar tasdiqlagach" in nurse.text
    await nurse.say("🗂 Xodimlar menyusi")
    assert "tugmalardan birini" in nurse.text
    assert await announce_requests(bot_env.bot, sessions, clinic) == 0  # hali rahbar yo'q
    admin = await staff(person, "admin")
    assert await announce_requests(bot_env.bot, sessions, clinic) == 1
    assert await announce_requests(bot_env.bot, sessions, clinic) == 0
    async with sessions() as s:
        request = await s.scalar(select(StaffRequest.id))
    await nurse.press(f"s:join_ok:{request}:")  # o'zini o'zi tasdiqlay olmaydi
    assert await linked(sessions, "hamshira1") is None
    await admin.tap("Ko‘rish va tasdiqlash", "❌ Rad etish")
    async with sessions() as s:
        await sync_clinic(s, clinic)  # bot qayta yonsa, rad etilgan so'rov yangilanmaydi
    assert await announce_requests(bot_env.bot, sessions, clinic) == 0
    await admin.tap("❌ Aliyeva", "✅ Tasdiqlayman")
    assert await linked(sessions, "hamshira1") == nurse.id and "Rahbar tasdiqladi" in nurse.text
    await nurse.say("🗂 Xodimlar menyusi")
    assert "Uyga chaqiruvlar" in nurse.labels()[0]
    await admin.press(f"s:join_ok:{request}:")
    assert "allaqachon" in admin.text


async def test_old_phone_owner_is_not_trusted(person, sessions, clinic):
    await staff(person, "admin")
    old = await person("nurse").register("Eski Egasi")
    async with sessions() as s:  # so'rovdan keyin raqam akkauntdan ketdi
        await s.execute(update(User).where(User.id == old.id).values(phone=None))
        await s.commit()
        request = await s.scalar(select(StaffRequest.id))
    admin = person("admin")
    await admin.press(f"s:join_ok:{request}:")
    assert "eskirgan" in admin.text and await linked(sessions, "hamshira1") is None


async def test_moved_phone_loses_rights_at_once(person, sessions):
    await staff(person, "admin")
    desk = await staff(person, "desk")
    thief = person("laylo")
    thief.phone = desk.phone
    await thief.register("Begona Odam")
    assert await linked(sessions, "royxat") is None and "Rahbar tasdiqlagach" in thief.text
    await thief.say("/delete_me")
    await thief.tap("Ha, o‘chirilsin")
    assert await count(sessions, StaffRequest) == 0


async def test_second_admin_agrees_to_broadcast(person, sessions, clinic, bot_env, time):
    first, second = await staff(person, "admin"), await person("laylo").register("Aliyeva Laylo")
    async with sessions() as s:
        s.add(
            Staff(code="rahbar2", name="Ikkinchi", phone="+998904445566", role="admin", telegram_id=second.id)
        )
        await s.commit()

    async def write():
        await first.say("🗂 Xodimlar menyusi")
        await first.tap("E’lon yuborish")
        await first.say("Ertaga dam olish kuni")
        await first.tap("📣 Yuborish")

    await write()
    assert "boshqa rahbarga" in first.text and await count(sessions, Broadcast) == 0
    await first.press("s:draft_ok:1:")  # o'z e'lonini o'zi tasdiqlay olmaydi
    assert await count(sessions, Broadcast) == 0
    await second.tap("O‘qish va tasdiqlash")
    assert "Ertaga dam olish kuni" in second.got[-2].text
    message, button = second.button("Tasdiqlayman")
    await second.tap("Tasdiqlayman")
    await second.press(button.callback_data, message)
    assert await count(sessions, Broadcast) == 1 and "tasdiqlandi" in first.text
    assert await send_broadcasts(bot_env.bot, sessions, clinic) == 2
    await write()
    time.go(days=1, minutes=1)
    await second.tap("O‘qish va tasdiqlash")
    assert "muddati o‘tgan" in second.text
    await write()
    assert await count(sessions, BroadcastDraft) == 1  # eskisi tozalandi
    await second.tap("O‘qish va tasdiqlash", "❌ Rad etish")
    assert "rad etildi" in first.text and await count(sessions, Broadcast) == 1


async def test_views_are_logged(person, sessions):
    anvar = await person("anvar").register()
    await anvar.book("Pediatr", "Du 04.01", "10:00", "✅ Yozilish")
    desk = await staff(person, "desk")
    await desk.tap("📋 Navbat", "Yusupova", "10:00")
    await desk.say("🗂 Xodimlar menyusi")
    await desk.tap("Bemorni yozish")
    await desk.say("90 111 22 33")
    async with sessions() as s:
        seen = set(await s.scalars(select(Audit.action).where(Audit.telegram_id == desk.id)))
    assert {"queue_viewed", "visit_viewed", "desk_search"} <= seen
