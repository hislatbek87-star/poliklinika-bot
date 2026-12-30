"""TEST_DB=postgres bo'lsa testlar haqiqiy PostgreSQL'da, aks holda SQLite'da yuradi."""

import os
import re
from datetime import datetime, timedelta

import pytest
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.test import Blueprint
from aiogram.types import Contact, Document, InlineKeyboardMarkup, Location

from app import clock
from app.clinic import load_clinic, sync_clinic
from app.main import make_dispatcher
from app.models import Base, open_db
from app.storage import DbStorage

MONDAY = datetime(2027, 1, 4, 7, 30)
PHONES = {
    "admin": "998000000010", "desk": "998000000011", "nurse": "998000000012", "lab": "998000000014",
    "karimova": "998000000001", "rahimov": "998000000002", "anvar": "998901112233", "laylo": "998904445566",
}  # fmt: skip


@pytest.fixture(scope="session")
def pg_url(tmp_path_factory):
    if os.getenv("TEST_DB") != "postgres":
        yield None
        return
    import pgserver

    server = pgserver.get_server(tmp_path_factory.mktemp("pg"))
    yield server.get_uri().replace("postgresql://", "postgresql+asyncpg://")
    server.cleanup()


@pytest.fixture
def time(monkeypatch):
    class Time:
        now = MONDAY

        def go(self, **delta):
            self.now += timedelta(**delta)

    value = Time()
    monkeypatch.setattr(clock, "now", lambda: value.now)
    return value


@pytest.fixture
def clinic():
    return load_clinic("tests/clinic.yaml")


@pytest.fixture
async def sessions(pg_url, tmp_path, time, clinic):
    engine, sessions = await open_db(pg_url or f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
        await c.run_sync(Base.metadata.create_all)
    async with sessions() as s:
        await sync_clinic(s, clinic)
    yield sessions
    await engine.dispose()


@pytest.fixture
def bot_blueprint():
    world = Blueprint(default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    for number, name in enumerate(PHONES, 1001):
        world.add_private_chat(world.add_user(name, id=number))
    return world


_dispatcher = None


@pytest.fixture
def bot_dispatcher(sessions, clinic):
    global _dispatcher  # routerlar faqat bitta dispetcherga ulanadi
    if _dispatcher is None:
        _dispatcher = make_dispatcher(sessions, clinic)
    _dispatcher["sessions"], _dispatcher["clinic"] = sessions, clinic
    return _dispatcher


class Person:
    def __init__(self, env, name):
        self.env, self.id, self.phone = env, 1001 + list(PHONES).index(name), PHONES[name]
        self.actor = env.user(self.id)

    @property
    def got(self):
        """Bot yuborgan xabarlar, eskidan yangiga."""
        return [m for m in self.actor.chat.messages if m.from_user and m.from_user.is_bot]

    @property
    def text(self):
        return self.got[-1].text or ""

    async def say(self, text=None, **fields):
        await self.actor.send(text, fields=fields or None)

    def button(self, label):
        for message in reversed(self.got):
            if isinstance(message.reply_markup, InlineKeyboardMarkup):
                for row in message.reply_markup.inline_keyboard:
                    for button in row:
                        if label in button.text:
                            return message, button
        raise AssertionError(f"«{label}» tugmasi yo'q. Oxirgi xabar: {self.text!r}")

    def labels(self):
        markup = self.got[-1].reply_markup
        return [b.text for row in markup.inline_keyboard for b in row] if markup else []

    async def tap(self, *labels):
        for label in labels:
            message, button = self.button(label)
            await self.actor.click(button, message=message)

    async def press(self, data, message=None):
        """Eski yoki soxta tugma: ma'lumot to'g'ridan-to'g'ri beriladi."""
        from aiogram.types import CallbackQuery, Update

        query = CallbackQuery(
            id=f"raw{len(self.env.calls.entries)}-{data}", from_user=self.actor.user.as_user(),
            chat_instance="x", message=message or self.got[-1], data=data,
        )  # fmt: skip
        update = Update(update_id=10_000_000 + len(self.env.calls.entries), callback_query=query)
        await self.env.dispatcher.feed_update(self.env.bot, update)

    async def share_phone(self, phone=None, owner=None):
        contact = Contact(phone_number=phone or self.phone, first_name="X", user_id=owner or self.id)
        await self.say(contact=contact)

    async def register(self, name="Karimov Anvar", birth="25.03.1980"):
        await self.say("/start")
        await self.tap("Roziman")
        await self.share_phone()
        await self.say(name)
        await self.say(birth)
        assert "Ro‘yxatdan o‘tdingiz" in self.text
        return self

    async def book(self, *steps):
        await self.say("📅 Shifokor qabuliga yozilish")
        await self.tap(*steps)

    async def send_pdf(self, name="qon tahlili.pdf", mime="application/pdf"):
        file = Document(file_id="PDF-1", file_unique_id="u1", file_name=name, mime_type=mime, file_size=1000)
        await self.say(document=file)

    async def send_location(self):
        await self.say(location=Location(latitude=41.3, longitude=69.2))


@pytest.fixture
def person(bot_env, bot_dispatcher, sessions):
    bot_dispatcher.fsm.storage = DbStorage(sessions)  # testda ham haqiqiy ombor
    return lambda name: Person(bot_env, name)


@pytest.fixture(autouse=True)
def no_hidden_errors(request, caplog):
    """Foydalanuvchiga «nosozlik» deb yashirilgan xato testni yiqitsin."""
    yield
    if "expects_error" not in request.keywords:
        errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
        assert not errors, errors


def ticket(text):
    return re.search(r"Talon № (\S+)", text)[1]
