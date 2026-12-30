"""Har bir yangilanishga baza sessiyasi, foydalanuvchi va xodimni biriktiradi."""

from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import date
from typing import Any

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Filter
from aiogram.types import CallbackQuery, Message, TelegramObject
from aiogram.utils.callback_answer import CallbackAnswer, CallbackAnswerMiddleware
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from . import clock
from .models import Appointment, Audit, Patient, Staff, User


class Context(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        person = data.get("event_from_user")
        async with data["sessions"]() as s:
            user = await s.get(User, person.id) if person else None
            if user and not user.reachable:  # botni qayta ochdi
                user.reachable = True
                await s.commit()
            data["s"], data["user"] = s, user
            data["staff"] = (
                await s.scalar(select(Staff).where(Staff.telegram_id == person.id)) if user else None
            )
            return await handler(event, data)


class AnswerTap(CallbackAnswerMiddleware):
    """Har bir bosishga javob beradi. Bosish eskirgan bo'lsa (bot to'xtab turgan), amal baribir hisob."""

    async def answer(self, event: CallbackQuery, callback_answer: CallbackAnswer) -> Any:
        with suppress(TelegramBadRequest):
            return await super().answer(event, callback_answer)


class Registered(Filter):
    async def __call__(self, _event: TelegramObject, user: User | None = None) -> bool:
        return user is not None


class Role(Filter):
    """Huquq har bosishda tekshiriladi, menyu chizilganda emas."""

    def __init__(self, *roles: str) -> None:
        self.roles = roles

    async def __call__(self, _event: TelegramObject, staff: Staff | None = None) -> bool:
        return staff is not None and (not self.roles or staff.role in self.roles)


async def own_patients(s: AsyncSession, user: User) -> list[Patient]:
    found = await s.scalars(select(Patient).where(Patient.user_id == user.id).order_by(Patient.id))
    return list(found)


async def own_patient(s: AsyncSession, user: User, patient_id: int) -> Patient | None:
    return await s.scalar(select(Patient).where(Patient.id == patient_id, Patient.user_id == user.id))


async def attach_patient(s: AsyncSession, user: User, name: str, birth: date, relation: str) -> bool:
    """Bemorni kabinetga qo'shadi. Ro'yxatxona uni avval yozgan bo'lsa, qabullari ham ulanadi.

    Telefon, tug'ilgan sana va ism birga mos kelishi shart: bitta raqamni oiladagi bir necha kishi ishlatadi.
    """
    words = set(name.casefold().split())
    desk = await s.scalars(
        select(Patient)
        .where(Patient.user_id.is_(None), Patient.phone == user.phone, Patient.birth_date == birth)
        .order_by(Patient.id)
    )
    same = [p for p in desk if words <= (known := set(p.name.casefold().split())) or known <= words]
    patient = same[0] if same else Patient(birth_date=birth)
    patient.user_id, patient.phone, patient.name, patient.relation = user.id, None, name, relation
    s.add(patient)
    for extra in same[1:]:
        await s.execute(
            update(Appointment).where(Appointment.patient_id == extra.id).values(patient_id=patient.id)
        )
        await s.execute(delete(Patient).where(Patient.id == extra.id))
    return bool(same)


async def audit(s: AsyncSession, event: Message | CallbackQuery, action: str, object_id: int | None) -> None:
    s.add(Audit(at=clock.now(), telegram_id=event.from_user.id, action=action, object_id=object_id))
    await s.commit()
