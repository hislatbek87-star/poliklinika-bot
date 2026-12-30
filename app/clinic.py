"""data/clinic.yaml — muassasa ma'lumotlarining yagona manbasi. Bot har yonganda bazaga ko'chiriladi."""

import logging
import re
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import clock
from .models import DOCTOR, ROLES, UPCOMING, Appointment, Area, Doctor, Shift, Staff, StaffRequest, User
from .staffing import link_or_request
from .util import normalize_phone

log = logging.getLogger(__name__)
DAYS = {"du": 0, "se": 1, "ch": 2, "pa": 3, "ju": 4, "sh": 5, "ya": 6}


class ClinicError(Exception):
    """clinic.yaml to'ldirilishidagi xato; matni to'g'ridan-to'g'ri ko'rsatiladi."""


@dataclass(frozen=True)
class Vaccine:
    months: int
    age: str
    name: str
    protects: str


@dataclass(frozen=True)
class Screening:
    name: str
    from_age: int
    every_years: int
    note: str


@dataclass(frozen=True)
class Region:
    """Uyga chaqiruv qabul qilinadigan hudud: xaritadagi to'rtburchak, aniq chegara emas."""

    name: str
    lat: tuple[float, float]
    lon: tuple[float, float]

    def covers(self, latitude: float, longitude: float) -> bool:
        return self.lat[0] <= latitude <= self.lat[1] and self.lon[0] <= longitude <= self.lon[1]


def _region(item: dict[str, Any] | None) -> Region | None:
    if not item:
        return None
    try:
        (south, north), (west, east) = (sorted(map(float, item[key])) for key in ("lat", "lon"))
    except ValueError as error:
        raise ClinicError(f"region: lat va lon ikkitadan son bo'lsin: {error}") from error
    return Region(item["name"], (south, north), (west, east))


@dataclass(frozen=True)
class Clinic:
    name: str
    address: str
    phone: str
    hours: str
    emergency: str
    latitude: float | None
    longitude: float | None
    booking_days: int
    reminder_hours: int
    max_bookings: int
    region: Region | None
    vaccines: tuple[Vaccine, ...]
    screenings: tuple[Screening, ...]
    raw: dict[str, Any]


def _shifts(code: str, schedule: dict[str, list[str]]) -> list[tuple[int, time, time]]:
    result = []
    for day, spans in schedule.items():
        if day not in DAYS:
            raise ClinicError(f"{code}: «{day}» kuni noto'g'ri. To'g'risi: {', '.join(DAYS)}")
        for span in spans:
            match = re.fullmatch(r"(\d\d:\d\d)-(\d\d:\d\d)", str(span))
            if not match:
                raise ClinicError(f"{code}: «{span}» vaqti noto'g'ri. Namuna: \"08:00-12:00\"")
            start, end = (time.fromisoformat(part) for part in match.groups())
            if start >= end:
                raise ClinicError(f"{code}: «{span}» — boshlanishi tugashidan keyin")
            result.append((DAYS[day], start, end))
    return result


def _phone(owner: str, value: Any) -> str:
    phone = normalize_phone(str(value or ""))
    if not phone:
        raise ClinicError(f"{owner}: telefon raqami noto'g'ri: {value}")
    return phone


def load_clinic(path: str | Path) -> Clinic:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    try:
        info = raw["clinic"]
        location = info.get("location") or {}
        clinic = Clinic(
            name=info["name"],
            address=info["address"],
            phone=str(info["phone"]),
            hours=info["hours"],
            emergency=str(info["emergency"]),
            latitude=location.get("latitude"),
            longitude=location.get("longitude"),
            booking_days=int(info["booking_days"]),
            reminder_hours=int(info["reminder_hours"]),
            max_bookings=int(info["max_bookings"]),
            region=_region(info.get("region")),
            vaccines=tuple(Vaccine(**item) for item in raw.get("vaccines") or []),
            screenings=tuple(Screening(**item) for item in raw.get("screenings") or []),
            raw=raw,
        )
        codes = [item["code"] for item in [*raw["doctors"], *(raw.get("staff") or [])]]
        phones = [
            _phone(item["code"], item["phone"]) for item in [*raw["doctors"], *(raw.get("staff") or [])]
        ]
        for doctor in raw["doctors"]:
            _shifts(doctor["code"], doctor["schedule"])
        for person in raw.get("staff") or []:
            if person["role"] not in ROLES or person["role"] == DOCTOR:
                raise ClinicError(f"{person['code']}: «{person['role']}» roli noto'g'ri")
        for area in raw.get("areas") or []:
            if area["doctor"] not in codes or (area.get("nurse") and area["nurse"] not in codes):
                raise ClinicError(f"{area['mahalla']}: shifokor yoki hamshira kodi ro'yxatda yo'q")
    except (KeyError, TypeError) as error:
        raise ClinicError(f"clinic.yaml to'liq emas: {error}") from error
    for values, what in ((codes, "kod"), (phones, "telefon")):
        repeated = {value for value in values if values.count(value) > 1}
        if repeated:
            raise ClinicError(f"Takrorlangan {what}: {', '.join(map(str, repeated))}")
    return clinic


async def sync_clinic(s: AsyncSession, clinic: Clinic) -> None:
    raw = clinic.raw
    doctors = {d.code: d for d in await s.scalars(select(Doctor))}
    people = {p.code: p for p in await s.scalars(select(Staff))}
    wanted: list[tuple[str, str, str, str, Doctor | None]] = []

    for item in raw["doctors"]:
        doctor = doctors.setdefault(item["code"], Doctor(code=item["code"]))
        doctor.name, doctor.specialty, doctor.room = item["name"], item["specialty"], str(item["room"])
        doctor.slot_minutes, doctor.active = int(item.get("slot_minutes", 15)), True
        s.add(doctor)
        wanted.append((item["code"], item["name"], _phone(item["code"], item["phone"]), DOCTOR, doctor))
    for item in raw.get("staff") or []:
        wanted.append((item["code"], item["name"], _phone(item["code"], item["phone"]), item["role"], None))
    await s.flush()

    listed = {item["code"] for item in raw["doctors"]}
    for code, doctor in doctors.items():
        doctor.active = code in listed
    await s.execute(delete(Shift))
    for item in raw["doctors"]:
        for weekday, start, end in _shifts(item["code"], item["schedule"]):
            s.add(Shift(doctor_id=doctors[item["code"]].id, weekday=weekday, start=start, end=end))

    codes = {row[0] for row in wanted}
    old_phones = {code: person.phone for code, person in people.items()}
    for code, person in list(people.items()):
        if code not in codes:
            await s.delete(people.pop(code))
        else:  # ikki xodim raqami almashganda yagona-indeksga urilmaslik uchun
            person.phone = f"~{person.id}"
    await s.flush()
    for code, name, phone, role, doctor in wanted:
        person = people.setdefault(code, Staff(code=code))
        if old_phones.get(code) != phone:  # raqam boshqaniki bo'ldi: eski egasi huquqini yo'qotadi
            person.telegram_id = None
        person.name, person.phone, person.role = name, phone, role
        person.doctor_id = doctor.id if doctor else None
        s.add(person)
        await s.flush()
        if old_phones.get(code) != phone:
            await s.execute(delete(StaffRequest).where(StaffRequest.staff_id == person.id))
        if person.telegram_id is None:  # xodim faylga qo'shilishidan oldin botda raqamini tasdiqlagan
            owner = await s.scalar(select(User.id).where(User.phone == phone))
            busy = owner and await s.scalar(select(Staff.id).where(Staff.telegram_id == owner))
            if owner and not busy:
                await link_or_request(s, person, owner)
    await s.flush()

    areas = {(a.mahalla, a.street): a for a in await s.scalars(select(Area))}
    kept = set()
    for item in raw.get("areas") or []:
        for street in item["streets"]:
            key = (item["mahalla"], str(street))
            kept.add(key)
            area = areas.get(key) or Area(mahalla=key[0], street=key[1])
            area.doctor_id = doctors[item["doctor"]].id
            area.nurse_id = people[item["nurse"]].id if item.get("nurse") else None
            s.add(area)
    for key, area in areas.items():
        if key not in kept:
            await s.delete(area)
    await s.commit()

    stranded = await s.execute(
        select(Doctor.name, func.count())
        .join(Appointment, Appointment.doctor_id == Doctor.id)
        .where(Doctor.active.is_(False), Appointment.status.in_(UPCOMING), Appointment.start_at > clock.now())
        .group_by(Doctor.name)
    )
    for name, count in stranded:
        log.warning("%s ro'yxatdan olingan, lekin unga %s kelgusi qabul yozilgan", name, count)
