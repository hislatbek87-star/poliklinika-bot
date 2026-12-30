"""Sof qoidalar: sana, telefon, sozlama fayli, emlash muddatlari."""

import copy
from datetime import date

import pytest
import yaml
from sqlalchemy import select

from app.clinic import ClinicError, load_clinic, sync_clinic
from app.models import Area, Doctor, Patient, Staff, User
from app.prevention import upcoming, vaccinations
from app.util import add_months, age_on, clean_name, normalize_phone, parse_date, parse_period


def test_parsing():
    assert parse_date("5.3.1980") == parse_date("05/03/1980") == date(1980, 3, 5)
    assert parse_date("31.02.2000") is None and parse_date("kecha") is None
    assert parse_period("05.01.2027 - 12.01.2027") == (date(2027, 1, 5), date(2027, 1, 12))
    assert parse_period("05.01.2027") == (date(2027, 1, 5), date(2027, 1, 5))
    assert parse_period("12.01.2027 - 05.01.2027") is None and parse_period("32.01.2027") is None
    assert normalize_phone("90 123-45-67") == normalize_phone("+998 (90) 1234567") == "+998901234567"
    assert normalize_phone("123") is None


@pytest.mark.parametrize("name", ["Karimov Anvar", "O‘ktamova Gulnora", "Каримов Анвар", "To'raev  Ali"])
def test_real_names_pass(name):
    assert clean_name(name) == " ".join(name.split())


@pytest.mark.parametrize("name", ["Anvar", "Karimov 5", "<b>Ali</b> Vali", "", "/start x"])
def test_bad_names_fail(name):
    assert clean_name(name) is None


def test_ages_and_months():
    assert add_months(date(2026, 12, 31), 2) == date(2027, 2, 28)
    assert add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)
    assert age_on(date(2009, 1, 5), date(2027, 1, 4)) == 17
    assert age_on(date(2009, 1, 4), date(2027, 1, 4)) == 18


def test_prevention_dates(clinic):
    today = date(2027, 1, 4)
    baby = Patient(birth_date=date(2026, 11, 10))
    assert len(vaccinations(clinic, baby)) == 11
    assert upcoming(clinic, baby, today)[0].due == date(2027, 1, 10)  # 2 oylik
    assert "OPV-1" in upcoming(clinic, baby, today)[0].title
    adult = Patient(birth_date=date(1980, 1, 6))
    assert upcoming(clinic, adult, today)[0].due == date(2027, 1, 6)
    young = Patient(birth_date=date(1995, 1, 6))
    assert upcoming(clinic, young, today)[0].due == date(2035, 1, 6)


def broken(tmp_path, change):
    raw = yaml.safe_load(open("tests/clinic.yaml", encoding="utf-8"))
    change(raw)
    path = tmp_path / "clinic.yaml"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r["doctors"][0].pop("room") and r["doctors"][0].update(schedule={"xx": []}),
        lambda r: r["doctors"][0].update(schedule={"du": ["12:00-08:00"]}),
        lambda r: r["staff"][0].update(role="boss"),
        lambda r: r["staff"][0].update(phone=r["staff"][1]["phone"]),
        lambda r: r["areas"][0].update(doctor="nobody"),
        lambda r: r["clinic"].pop("phone"),
    ],
)
def test_config_mistakes_are_named(tmp_path, change):
    with pytest.raises(ClinicError):
        load_clinic(broken(tmp_path, change))


async def test_resync_keeps_ids_and_revokes_old_phone(sessions, clinic, tmp_path):
    async with sessions() as s:
        ids = {d.code: d.id for d in await s.scalars(select(Doctor))}
        for person in await s.scalars(select(Staff)):
            person.telegram_id = person.id
        await s.commit()

    def change(raw):
        raw["doctors"].pop()
        first, second = raw["staff"][0], raw["staff"][1]
        first["phone"], second["phone"] = second["phone"], first["phone"]
        raw["staff"].pop()
        raw["areas"].pop()

    new = load_clinic(broken(tmp_path, change))
    async with sessions() as s:
        await sync_clinic(s, copy.deepcopy(new))
        doctors = {d.code: d for d in await s.scalars(select(Doctor))}
        assert {code: d.id for code, d in doctors.items()} == ids
        assert not doctors["tursunov"].active and doctors["karimova"].active
        staff = {p.code: p for p in await s.scalars(select(Staff))}
        assert "laboratoriya" not in staff
        assert staff["rahbar"].telegram_id is None and staff["royxat"].telegram_id is None
        assert staff["hamshira1"].telegram_id is not None
        assert {a.mahalla for a in await s.scalars(select(Area))} == {"Bog‘ishamol"}


async def test_staff_added_after_registering_is_recognised(sessions, clinic, time):
    async with sessions() as s:
        s.add(User(id=77, phone="+998000000010", consent_at=time.now))
        await s.commit()
        await sync_clinic(s, clinic)
        assert await s.scalar(select(Staff.telegram_id).where(Staff.code == "rahbar")) == 77
