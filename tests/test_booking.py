"""Navbat mantig'i, jumladan bir vaqtning o'zida ikki kishi."""

import asyncio
import os
from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from app.booking import BookingError, SlotTaken, book, close_period, days
from app.models import CANCELLED, Appointment, Closure, Doctor, Patient, User

NINE = datetime(2027, 1, 5, 9, 0)


async def people(sessions, count):
    async with sessions() as s:
        for n in range(1, count + 1):
            s.add(User(id=n, phone=f"+99890{n:07}", consent_at=NINE))
            await s.flush()
            s.add(Patient(id=n, user_id=n, name=f"Bemor {n}", birth_date=date(1990, 1, 1), relation="self"))
        await s.commit()


async def doctor_id(sessions, code="karimova"):
    async with sessions() as s:
        return await s.scalar(select(Doctor.id).where(Doctor.code == code))


async def try_book(sessions, clinic, doctor, slot, patient):
    async with sessions() as s:
        try:
            return (await book(s, clinic, doctor, slot, await s.get(Patient, patient)))[0].id
        except BookingError as error:
            return error


async def test_only_one_of_many_gets_the_slot(sessions, clinic):
    await people(sessions, 12)
    doctor = await doctor_id(sessions)
    results = await asyncio.gather(*(try_book(sessions, clinic, doctor, NINE, n) for n in range(1, 13)))
    assert sum(isinstance(r, int) for r in results) == 1
    assert all(isinstance(r, (int, SlotTaken)) for r in results), results


@pytest.mark.skipif(os.getenv("TEST_DB") != "postgres", reason="SQLite qatorni qulflamaydi (FOR UPDATE)")
async def test_closing_never_leaves_a_live_booking(sessions, clinic):
    await people(sessions, 6)
    doctor = await doctor_id(sessions)

    async def close():
        async with sessions() as s:
            return await close_period(s, doctor, NINE.date(), NINE.date())

    slots = [NINE.replace(minute=m, hour=h) for h in (9, 10) for m in (0, 15, 30)]
    await asyncio.gather(
        *(try_book(sessions, clinic, doctor, slot, n) for n, slot in enumerate(slots, 1)), close()
    )
    async with sessions() as s:
        alive = select(func.count()).select_from(Appointment).where(Appointment.status != CANCELLED)
        assert await s.scalar(alive) == 0
        assert await s.scalar(select(func.count()).select_from(Closure)) == 1


async def test_slots_follow_schedule(sessions, time):
    async with sessions() as s:
        doctor = await s.scalar(select(Doctor).where(Doctor.code == "karimova"))
        week = await days(s, doctor, date(2027, 1, 4), 7)
        assert [d.day.weekday() for d in week] == [0, 1, 2, 3, 4, 5]  # yakshanba yo'q
        assert len(week[0].free) == 24 and len(week[5].free) == 16
        hours = {slot.strftime("%H:%M") for slot in week[0].free}
        assert {"08:00", "11:45", "13:00", "14:45"} <= hours and not {"12:00", "15:00"} & hours
        time.now = datetime(2027, 1, 4, 11, 45)
        assert (await days(s, doctor, date(2027, 1, 4), 1))[0].free[
            0
        ].hour == 13  # o'tgan vaqt taklif qilinmaydi


@pytest.mark.parametrize(
    "slot",
    [
        datetime(2027, 1, 4, 7, 0),  # o'tgan
        datetime(2027, 1, 5, 9, 7),  # jadvalda yo'q
        datetime(2027, 1, 5, 12, 0),  # tushlik
        datetime(2027, 1, 10, 9, 0),  # yakshanba
        datetime(2027, 3, 1, 9, 0),  # juda uzoq
    ],
)
async def test_forged_slot_is_refused(sessions, clinic, slot):
    await people(sessions, 1)
    assert isinstance(await try_book(sessions, clinic, await doctor_id(sessions), slot, 1), SlotTaken)


async def test_limits(sessions, clinic):
    await people(sessions, 1)
    karimova, rahimov = await doctor_id(sessions), await doctor_id(sessions, "yusupova")
    first = await try_book(sessions, clinic, karimova, NINE, 1)
    assert await try_book(sessions, clinic, karimova, NINE, 1) == first  # ikki marta bosildi
    assert "allaqachon" in str(await try_book(sessions, clinic, karimova, NINE.replace(hour=10), 1))
    assert "boshqa shifokorga" in str(await try_book(sessions, clinic, rahimov, NINE, 1))
