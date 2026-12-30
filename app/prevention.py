"""Emlash kalendari va skrining muddatlari."""

from dataclasses import dataclass
from datetime import date

from .clinic import Clinic
from .models import Patient
from .util import add_months, age_on

ADULT = 18


@dataclass(frozen=True)
class Event:
    due: date
    title: str
    note: str
    key: str


def vaccinations(clinic: Clinic, patient: Patient) -> list[Event]:
    return [
        Event(add_months(patient.birth_date, v.months), v.name, v.protects, f"v:{v.name}")
        for v in clinic.vaccines
    ]


def screenings(clinic: Clinic, patient: Patient, today: date) -> list[Event]:
    """Har bir skriningning bugungi yoki navbatdagi muddati — tug'ilgan kuniga bog'langan."""
    result = []
    for item in clinic.screenings:
        due = add_months(patient.birth_date, 12 * item.from_age)
        while due < today:
            due = add_months(due, 12 * item.every_years)
        result.append(Event(due, item.name, item.note, f"s:{item.name}"))
    return result


def upcoming(clinic: Clinic, patient: Patient, today: date) -> list[Event]:
    age = age_on(patient.birth_date, today)
    events = vaccinations(clinic, patient) if age < ADULT else screenings(clinic, patient, today)
    return sorted((e for e in events if e.due >= today), key=lambda e: e.due)
