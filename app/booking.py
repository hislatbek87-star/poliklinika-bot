"""Navbat mantig'i: bo'sh vaqtlar, yozilish, bekor qilish, qabulni yopish."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from . import clock
from .clinic import Clinic
from .models import BOOKED, CANCELLED, UPCOMING, Appointment, Closure, Doctor, Patient, Shift


class BookingError(Exception):
    """Matni foydalanuvchiga ko'rsatiladi."""


class SlotTaken(BookingError):
    pass


@dataclass(frozen=True)
class Day:
    day: date
    free: list[datetime]
    busy: list[datetime]


async def days(s: AsyncSession, doctor: Doctor, first: date, count: int) -> list[Day]:
    """Shifokor ishlaydigan kunlar; o'tib ketgan vaqtlar hisobga olinmaydi."""
    now, last = clock.now(), first + timedelta(days=count - 1)
    shifts = list(await s.scalars(select(Shift).where(Shift.doctor_id == doctor.id).order_by(Shift.start)))
    closures = list(
        await s.scalars(
            select(Closure).where(
                Closure.doctor_id == doctor.id, Closure.date_from <= last, Closure.date_to >= first
            )
        )
    )
    taken = set(
        await s.scalars(
            select(Appointment.start_at).where(
                Appointment.doctor_id == doctor.id,
                Appointment.status != CANCELLED,
                Appointment.start_at >= datetime.combine(first, datetime.min.time()),
                Appointment.start_at < datetime.combine(last + timedelta(days=1), datetime.min.time()),
            )
        )
    )
    step, result = timedelta(minutes=doctor.slot_minutes), []
    for offset in range(count):
        day = first + timedelta(days=offset)
        if any(c.date_from <= day <= c.date_to for c in closures):
            continue
        slots = []
        for shift in shifts:
            if shift.weekday == day.weekday():
                slot, end = datetime.combine(day, shift.start), datetime.combine(day, shift.end)
                while slot + step <= end:
                    if slot > now:
                        slots.append(slot)
                    slot += step
        if slots:
            free = [slot for slot in slots if slot not in taken]
            result.append(Day(day, free, [slot for slot in slots if slot in taken]))
    return result


async def _lock_doctor(s: AsyncSession, doctor_id: int) -> Doctor | None:
    """Yozilish va qabulni yopish bir-birini kutadi (PostgreSQL'da qator qulflanadi)."""
    return await s.scalar(select(Doctor).where(Doctor.id == doctor_id).with_for_update())


async def book(
    s: AsyncSession,
    clinic: Clinic,
    doctor_id: int,
    start_at: datetime,
    patient: Patient,
    by_desk: bool = False,
) -> tuple[Appointment, bool]:
    """Yozilish va u yangimi. Bir tugma ikki marta bosilsa, o'sha talon qaytadi.

    Ro'yxatxonaga foydalanuvchining umumiy qabullar chegarasi qo'llanmaydi.
    """
    doctor = await _lock_doctor(s, doctor_id)
    if doctor is None or not doctor.active:
        raise BookingError("Bu shifokor hozir qabul qilmayapti.")
    mine = list(
        await s.scalars(
            select(Appointment)
            .join(Patient)
            .where(
                Patient.user_id == patient.user_id if patient.user_id else Patient.id == patient.id,
                Appointment.status.in_(UPCOMING),
                Appointment.start_at > clock.now(),
            )
        )
    )
    for item in mine:
        if item.patient_id != patient.id:
            continue
        if item.doctor_id == doctor_id and item.start_at == start_at:
            return item, False
        if item.doctor_id == doctor_id:
            raise BookingError(
                "Bu shifokorga allaqachon yozilgan. Vaqtni o‘zgartirish uchun avval eski qabulni bekor qiling."
            )
        if item.start_at == start_at:
            raise BookingError("Shu vaqtga boshqa shifokorga yozilgan. Boshqa vaqtni tanlang.")
    if not by_desk and len(mine) >= clinic.max_bookings:
        raise BookingError(f"Bir vaqtda {clinic.max_bookings} tadan ortiq qabulga yozilib bo‘lmaydi.")

    in_range = clock.today() <= start_at.date() < clock.today() + timedelta(days=clinic.booking_days)
    open_days = await days(s, doctor, start_at.date(), 1) if in_range else []
    if not open_days or start_at not in open_days[0].free:
        raise SlotTaken("Bu vaqt band bo‘lib qoldi. Boshqa vaqtni tanlang.")

    now = clock.now()
    soon = start_at - now <= timedelta(hours=clinic.reminder_hours)
    appointment = Appointment(
        doctor=doctor,
        patient=patient,
        start_at=start_at,
        status=BOOKED,
        created_at=now,
        reminded_at=now if soon else None,  # hozirgina yozildi, eslatma ortiqcha
    )
    s.add(appointment)
    try:
        await s.commit()
    except IntegrityError as error:
        await s.rollback()
        raise SlotTaken("Bu vaqtni hozirgina boshqa bemor band qildi. Boshqa vaqtni tanlang.") from error
    return appointment, True


async def change_status(s: AsyncSession, appointment_id: int, allowed: tuple[str, ...], new: str) -> bool:
    """Holatni faqat kutilgan holatdan o'zgartiradi; ikkinchi bosish hech narsani buzmaydi."""
    result = await s.execute(
        update(Appointment)
        .where(Appointment.id == appointment_id, Appointment.status.in_(allowed))
        .values(status=new)
    )
    await s.commit()
    return result.rowcount == 1


async def affected(s: AsyncSession, doctor_id: int, first: date, last: date) -> int:
    return await s.scalar(
        select(func.count()).select_from(Appointment).where(*_in_period(doctor_id, first, last))
    )


def _in_period(doctor_id: int, first: date, last: date) -> tuple:
    return (
        Appointment.doctor_id == doctor_id,
        Appointment.status.in_(UPCOMING),
        Appointment.start_at > clock.now(),
        Appointment.start_at >= datetime.combine(first, datetime.min.time()),
        Appointment.start_at < datetime.combine(last + timedelta(days=1), datetime.min.time()),
    )


async def close_period(s: AsyncSession, doctor_id: int, first: date, last: date) -> list[Appointment]:
    """Qabulni yopadi va shu kunlarga yozilganlarni bekor qiladi. Xabar berish kerak bo'lganlarni qaytaradi."""
    await _lock_doctor(s, doctor_id)
    same = await s.scalar(
        select(Closure).where(
            Closure.doctor_id == doctor_id, Closure.date_from == first, Closure.date_to == last
        )
    )
    if same is None:
        s.add(Closure(doctor_id=doctor_id, date_from=first, date_to=last))
    hit = list(await s.scalars(select(Appointment).where(*_in_period(doctor_id, first, last))))
    for appointment in hit:
        appointment.status = CANCELLED
    await s.commit()
    return hit
