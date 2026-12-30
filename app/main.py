"""Botni ishga tushirish: python -m app.main"""

import asyncio
import logging
import os
import sys

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import BotCommand, ErrorEvent
from dotenv import load_dotenv

from .access import AnswerTap, Context
from .clinic import Clinic, ClinicError, load_clinic, sync_clinic
from .handlers import area, booking, cabinet, desk, fallback, feedback, homecall, staff, start
from .jobs import start_jobs
from .models import Sessions, open_db
from .net import RetryNetwork
from .storage import DbStorage

log = logging.getLogger("app")
COMMANDS = [
    BotCommand(command="menu", description="Bosh menyu"),
    BotCommand(command="help", description="Yordam"),
    BotCommand(command="cancel", description="Boshlangan ishni to‘xtatish"),
    BotCommand(command="privacy", description="Shaxsiy ma’lumotlar"),
    BotCommand(command="delete_me", description="Ma’lumotlarimni o‘chirish"),
]


async def on_error(event: ErrorEvent) -> None:
    """Jurnalga faqat xato turi va joyi yoziladi; bemor ma'lumoti yozilmaydi."""
    trace = event.exception.__traceback__
    while trace and trace.tb_next:
        trace = trace.tb_next
    place = f"{trace.tb_frame.f_code.co_filename}:{trace.tb_lineno}" if trace else "?"
    log.error("update %s: %s at %s", event.update.update_id, type(event.exception).__name__, place)
    target = event.update.message or (event.update.callback_query and event.update.callback_query.message)
    if target:
        await target.answer(
            "Nosozlik yuz berdi, amal bajarilmagan bo‘lishi mumkin. /menu ni bosib tekshiring."
        )


def make_dispatcher(sessions: Sessions, clinic: Clinic, storage: BaseStorage | None = None) -> Dispatcher:
    dp = Dispatcher(
        storage=storage or DbStorage(sessions),
        events_isolation=SimpleEventIsolation(),
        sessions=sessions,
        clinic=clinic,
    )
    dp.message.filter(F.chat.type == "private")
    dp.callback_query.filter(F.message.chat.type == "private")
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(Context())
    dp.callback_query.middleware(AnswerTap())
    dp.include_routers(
        start.router, booking.router, cabinet.router, area.router,
        homecall.router, feedback.router, desk.router, staff.router, fallback.router,
    )  # fmt: skip
    dp.error.register(on_error)
    return dp


async def run() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.getenv("BOT_TOKEN")
    if not token:
        sys.exit("BOT_TOKEN yo'q. .env.example faylidan .env yarating va @BotFather bergan tokenni yozing.")
    try:
        clinic = load_clinic(os.getenv("CLINIC_FILE", "data/clinic.yaml"))
    except (ClinicError, OSError) as error:
        sys.exit(str(error))
    engine, sessions = await open_db(os.getenv("DATABASE_URL", "sqlite+aiosqlite:///data/bot.db"))
    async with sessions() as s:
        await sync_clinic(s, clinic)

    bot = Bot(token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.middleware(RetryNetwork())
    dp = make_dispatcher(sessions, clinic)
    await bot.set_my_commands(COMMANDS)
    jobs = start_jobs(bot, sessions, clinic)
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
