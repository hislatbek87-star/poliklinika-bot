"""Uyga chaqiruv hududi, kunlik limitlar va xarita xatosi."""

from dataclasses import replace

from aiogram.exceptions import TelegramNetworkError
from aiogram.types import Location

from app.clinic import load_clinic
from app.models import Feedback, HomeCall

from .test_patient import call_home, count
from .test_staff import staff


async def test_pin_outside_the_region_is_refused(person, bot_dispatcher, clinic):
    region = load_clinic("data/clinic.example.yaml").region
    assert region.covers(40.783, 72.344) and region.covers(40.73, 72.76)  # Andijon, Qo'rg'ontepa
    assert not region.covers(41.31, 69.24) and not region.covers(40.99, 71.0)  # Toshkent, Namangandan g'arb
    bot_dispatcher["clinic"] = replace(clinic, region=region)
    anvar = await person("anvar").register()
    await anvar.say("🏠 Shifokorni uyga chaqirish")
    await anvar.tap("Oilaviy shifokor", "Harorat")
    await anvar.send_location()  # Toshkent
    assert "Andijon viloyati" in anvar.text and "tashqarida" in anvar.text
    await anvar.say(location=Location(latitude=40.73, longitude=72.76))
    assert "Joylashuv olindi" in anvar.text


async def test_home_calls_have_a_daily_limit(person, sessions, time):
    desk = await staff(person, "desk")
    anvar = await person("anvar").register()
    for _ in range(5):
        await call_home(anvar)
        await anvar.tap("✅ Chaqirish")
        await desk.tap("Rad etish")
    await call_home(anvar)
    await anvar.tap("✅ Chaqirish")
    assert "soni tugadi" in anvar.text and await count(sessions, HomeCall) == 5
    time.go(days=1, minutes=1)
    await call_home(anvar)
    await anvar.tap("✅ Chaqirish")
    assert await count(sessions, HomeCall) == 6


async def test_letters_have_a_daily_limit(person, sessions):
    anvar = await person("anvar").register()
    for _ in range(6):
        await anvar.say("✍️ Taklif va murojaat")
        await anvar.say("Navbat uzun")
    assert "soni tugadi" in anvar.text and await count(sessions, Feedback) == 5


async def test_failed_map_does_not_stop_the_call(person, monkeypatch):
    first, second = await staff(person, "desk"), await staff(person, "karimova")
    anvar = await person("anvar").register()
    await call_home(anvar)

    async def broken(self, *args, **kwargs):
        raise TelegramNetworkError(method=None, message="timeout")

    monkeypatch.setattr("aiogram.Bot.send_location", broken)
    await anvar.tap("✅ Chaqirish")
    assert "yuborildi" in anvar.text
    for one in (first, second):
        assert any("Uyga chaqiruv №" in (m.text or "") for m in one.got)
