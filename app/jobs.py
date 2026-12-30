"""Fon ishlari: qabul eslatmasi, emlash/skrining eslatmasi, e'lon tarqatish."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from html import escape

from aiogram import Bot
from sqlalchemy import select, update

from . import clock
from .clinic import Clinic
from .models import BOOKED, Appointment, Broadcast, Notice, Patient, Sessions, StaffRequest, User
from .prevention import upcoming
from .staffing import admins
from .ui import ROLE_NAMES, Ap, Pt, St, kb, notify
from .util import long_date

log = logging.getLogger(__name__)
PREVENTION_DAYS = 3  # muddatdan necha kun oldin eslatish
DAYTIME = range(9, 20)  # emlash eslatmasi kechasi bezovta qilmaydi
PACE = 0.05  # e'londa sekundiga ~20 xabar: Telegram chegarasi ~30


async def remind_visits(bot: Bot, sessions: Sessions, clinic: Clinic) -> int:
    now, sent = clock.now(), 0
    async with sessions() as s:
        due = list(
            await s.scalars(
                select(Appointment)
                .join(Patient)
                .where(
                    Patient.user_id.is_not(None),
                    Appointment.status == BOOKED,
                    Appointment.reminded_at.is_(None),
                    Appointment.start_at > now,
                    Appointment.start_at <= now + timedelta(hours=clinic.reminder_hours),
                )
            )
        )
        for a in due:
            # Avval belgilab, keyin yuboramiz: bot qayta yonsa, ikkinchi marta bormaydi.
            claimed = await s.execute(
                update(Appointment)
                .where(
                    Appointment.id == a.id, Appointment.reminded_at.is_(None), Appointment.status == BOOKED
                )
                .values(reminded_at=now)
            )
            await s.commit()
            if claimed.rowcount and await notify(
                bot, sessions, a.patient.user_id,
                f"⏰ Bugun soat <b>{a.start_at:%H:%M}</b> da qabulingiz bor.\n\n"
                f"👤 {escape(a.patient.name)}\n🩺 {escape(a.doctor.name)}, {escape(a.doctor.room)}-xona\n"
                f"🎫 Talon № {a.ticket}\n\nKelasizmi?",
                reply_markup=kb(
                    [[("✅ Ha, boraman", Ap(act="come", id=a.id))], [("❌ Bora olmayman", Ap(act="cancel", id=a.id))]]
                ),
            ):  # fmt: skip
                sent += 1
    return sent


async def remind_prevention(bot: Bot, sessions: Sessions, clinic: Clinic) -> int:
    today, sent = clock.today(), 0
    if clock.now().hour not in DAYTIME:
        return 0
    async with sessions() as s:
        patients = await s.scalars(select(Patient).join(User).where(User.reminders, User.reachable))
        for patient in patients.all():
            events = [
                e
                for e in upcoming(clinic, patient, today)
                if e.due <= today + timedelta(days=PREVENTION_DAYS)
            ]
            for event in events:
                same = (Notice.patient_id == patient.id, Notice.key == event.key, Notice.due == event.due)
                if await s.scalar(select(Notice.id).where(*same)):
                    continue
                s.add(Notice(patient_id=patient.id, key=event.key, due=event.due))
                await s.commit()
                text = (
                    f"💉 {escape(patient.name)}: <b>{escape(event.title)}</b> muddati — {long_date(event.due)}.\n"
                    f"{escape(event.note)}\n\nAniq kunni shifokoringiz bilan kelishing."
                )
                markup = kb([[("📋 Jadvalni ko‘rish", Pt(act="plan", id=patient.id))]])
                sent += await notify(bot, sessions, patient.user_id, text, reply_markup=markup)
                await asyncio.sleep(PACE)
    return sent


async def announce_requests(bot: Bot, sessions: Sessions, _clinic: Clinic) -> int:
    """Yangi xodim so'rovini rahbarlarga bir marta yuboradi; keyin u menyuda ko'rinib turadi."""
    async with sessions() as s:
        chats = await admins(s)
        if not chats:
            return 0
        found = list(
            await s.scalars(
                select(StaffRequest).where(
                    StaffRequest.announced.is_(False), StaffRequest.rejected.is_(False)
                )
            )
        )
        for request in found:
            request.announced = True
            await s.commit()
            for chat_id in chats:
                await notify(
                    bot,
                    sessions,
                    chat_id,
                    f"👥 <b>{escape(request.staff.name)}</b> ({ROLE_NAMES[request.staff.role]}) "
                    "xodimlar menyusiga kirmoqchi.",
                    reply_markup=kb([[("Ko‘rish va tasdiqlash", St(act="join", id=request.id))]]),
                )
    return len(found)


async def send_broadcasts(bot: Bot, sessions: Sessions, _clinic: Clinic) -> int:
    total = 0
    async with sessions() as s:
        while news := await s.scalar(
            select(Broadcast).where(Broadcast.finished.is_(False)).order_by(Broadcast.id).limit(1)
        ):
            while (
                user_id := await s.scalar(
                    select(User.id)
                    .where(User.id > news.last_user_id, User.reachable)
                    .order_by(User.id)
                    .limit(1)
                )
            ) is not None:
                if await notify(bot, sessions, user_id, f"📣 {escape(news.body)}"):
                    news.sent += 1
                else:
                    news.failed += 1
                news.last_user_id = user_id
                await s.commit()
                total += 1
                await asyncio.sleep(PACE)
            news.finished = True
            await s.commit()
            await notify(
                bot,
                sessions,
                news.created_by,
                f"📣 E’lon tarqatildi. Yetdi: {news.sent}, yetmadi: {news.failed}.",
            )
    return total


async def _every(seconds: float, job: Callable[..., Awaitable[int]], *args: object) -> None:
    while True:
        try:
            await job(*args)
        except Exception:  # bitta xato fon ishini butunlay to'xtatmasin
            log.exception("%s failed", job.__name__)
        await asyncio.sleep(seconds)


def start_jobs(bot: Bot, sessions: Sessions, clinic: Clinic) -> list[asyncio.Task[None]]:
    plan = ((30, remind_visits), (1800, remind_prevention), (5, send_broadcasts), (10, announce_requests))
    return [asyncio.create_task(_every(seconds, job, bot, sessions, clinic)) for seconds, job in plan]
