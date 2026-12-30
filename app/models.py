from datetime import date, datetime, time
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Qabul holatlari
BOOKED, CONFIRMED, ARRIVED, DONE, NO_SHOW, CANCELLED = (
    "booked", "confirmed", "arrived", "done", "no_show", "cancelled",
)  # fmt: skip
UPCOMING = (BOOKED, CONFIRMED)
# Uyga chaqiruv holatlari
NEW, TAKEN, REJECTED = "new", "taken", "rejected"  # va DONE
# Xodim rollari
ADMIN, REGISTRAR, DOCTOR, NURSE, LAB = "admin", "registrar", "doctor", "nurse", "lab"
ROLES = (ADMIN, REGISTRAR, DOCTOR, NURSE, LAB)
SELF, CHILD, RELATIVE = "self", "child", "relative"


class Base(DeclarativeBase):
    pass


class Doctor(Base):
    __tablename__ = "doctors"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(150))
    specialty: Mapped[str] = mapped_column(String(100))
    room: Mapped[str] = mapped_column(String(50))
    slot_minutes: Mapped[int]
    active: Mapped[bool] = mapped_column(default=True)


class Shift(Base):
    __tablename__ = "shifts"
    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    weekday: Mapped[int]
    start: Mapped[time]
    end: Mapped[time]


class Closure(Base):
    """Shifokor qabuli yopilgan kunlar: ta'til, kasallik, o'qish."""

    __tablename__ = "closures"
    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    date_from: Mapped[date]
    date_to: Mapped[date]


class Staff(Base):
    """Xodim telefon raqami bo'yicha taniladi: botda raqamini tasdiqlagach telegram_id yoziladi."""

    __tablename__ = "staff"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(150))
    phone: Mapped[str] = mapped_column(String(20), unique=True)
    role: Mapped[str] = mapped_column(String(20))
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id", ondelete="SET NULL"))
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)


class StaffRequest(Base):
    """Raqami ro'yxatdagi xodimnikiga mos kelgan, lekin rahbar hali tasdiqlamagan akkaunt."""

    __tablename__ = "staff_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    staff_id: Mapped[int] = mapped_column(ForeignKey("staff.id", ondelete="CASCADE"), unique=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime]
    announced: Mapped[bool] = mapped_column(default=False)
    rejected: Mapped[bool] = mapped_column(default=False)
    staff: Mapped[Staff] = relationship(lazy="joined")


class Area(Base):
    __tablename__ = "areas"
    __table_args__ = (UniqueConstraint("mahalla", "street"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    mahalla: Mapped[str] = mapped_column(String(100))
    street: Mapped[str] = mapped_column(String(100))
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"))
    nurse_id: Mapped[int | None] = mapped_column(ForeignKey("staff.id", ondelete="SET NULL"))
    doctor: Mapped[Doctor] = relationship(lazy="joined")
    nurse: Mapped[Staff | None] = relationship(lazy="joined")


class User(Base):
    """Ro'yxatdan o'tgan Telegram foydalanuvchisi. id — uning Telegram raqami."""

    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    phone: Mapped[str | None] = mapped_column(String(20), index=True)
    consent_at: Mapped[datetime]
    area_id: Mapped[int | None] = mapped_column(ForeignKey("areas.id", ondelete="SET NULL"))
    reachable: Mapped[bool] = mapped_column(default=True)
    reminders: Mapped[bool] = mapped_column(default=True)
    area: Mapped[Area | None] = relationship(lazy="joined")


class Patient(Base):
    """user_id bo'sh bo'lsa, bemorni ro'yxatxona yozgan va u botda yo'q; phone faqat shunda to'ldiriladi."""

    __tablename__ = "patients"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    phone: Mapped[str | None] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(100))
    birth_date: Mapped[date]
    relation: Mapped[str] = mapped_column(String(20))
    user: Mapped[User | None] = relationship(lazy="joined")

    @property
    def contact(self) -> str:
        return (self.user.phone if self.user else self.phone) or "—"


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        # Bitta vaqtga ikki kishi yozila olmasligini bazaning o'zi kafolatlaydi.
        Index(
            "uq_active_slot",
            "doctor_id",
            "start_at",
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
            sqlite_where=text("status <> 'cancelled'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"))
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    start_at: Mapped[datetime] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(String(20), default=BOOKED)
    created_at: Mapped[datetime]
    reminded_at: Mapped[datetime | None]
    doctor: Mapped[Doctor] = relationship(lazy="joined")
    patient: Mapped[Patient] = relationship(lazy="joined")

    @property
    def ticket(self) -> str:
        """Shifokor va kun ichida takrorlanmaydi, chunki vaqtning o'zidan tuziladi."""
        return f"{self.doctor_id}-{self.start_at:%H%M}"


class HomeCall(Base):
    __tablename__ = "home_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    target: Mapped[str] = mapped_column(String(20))  # DOCTOR yoki NURSE
    reason: Mapped[str] = mapped_column(Text)
    address: Mapped[str] = mapped_column(Text)
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
    status: Mapped[str] = mapped_column(String(20), default=NEW)
    created_at: Mapped[datetime]
    staff_id: Mapped[int | None] = mapped_column(ForeignKey("staff.id", ondelete="SET NULL"))
    patient: Mapped[Patient] = relationship(lazy="joined")
    staff: Mapped[Staff | None] = relationship(lazy="joined")


class LabResult(Base):
    __tablename__ = "lab_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(150))
    file_id: Mapped[str] = mapped_column(String(250))
    created_at: Mapped[datetime]
    patient: Mapped[Patient] = relationship(lazy="joined")


class Feedback(Base):
    __tablename__ = "feedback"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    appointment_id: Mapped[int | None] = mapped_column(
        ForeignKey("appointments.id", ondelete="SET NULL"), unique=True
    )
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id"))
    rating: Mapped[int | None]
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime]
    doctor: Mapped[Doctor | None] = relationship(lazy="joined")


class Notice(Base):
    """Yuborilgan emlash/skrining eslatmasi: bir marta yuborilishi uchun."""

    __tablename__ = "notices"
    __table_args__ = (UniqueConstraint("patient_id", "key", "due"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(200))
    due: Mapped[date]


class Broadcast(Base):
    """E'lon. last_user_id tufayli bot qayta yonganda kelgan joyidan davom etadi."""

    __tablename__ = "broadcasts"
    id: Mapped[int] = mapped_column(primary_key=True)
    body: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime]
    last_user_id: Mapped[int] = mapped_column(BigInteger, default=0)
    sent: Mapped[int] = mapped_column(default=0)
    failed: Mapped[int] = mapped_column(default=0)
    finished: Mapped[bool] = mapped_column(default=False)


class BroadcastDraft(Base):
    """Ikkinchi rahbar tasdig'ini kutayotgan e'lon."""

    __tablename__ = "broadcast_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    body: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime]


class Audit(Base):
    """Tibbiy ma'lumotga kim, qachon tegdi. Mazmuni yozilmaydi."""

    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime]
    telegram_id: Mapped[int] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(50))
    object_id: Mapped[int | None]


class FormState(Base):
    """To'ldirilayotgan shakllar: bot qayta yonsa ham yo'qolmaydi."""

    __tablename__ = "form_states"
    key: Mapped[str] = mapped_column(String(150), primary_key=True)
    state: Mapped[str | None] = mapped_column(String(100))
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


@event.listens_for(Engine, "connect")
def _sqlite_foreign_keys(connection: Any, _record: Any) -> None:
    if "sqlite" in type(connection).__module__:
        connection.execute("PRAGMA foreign_keys=ON")


Sessions = async_sessionmaker[AsyncSession]


async def open_db(url: str) -> tuple[Any, Sessions]:
    engine = create_async_engine(
        url, pool_pre_ping=True, hide_parameters=True
    )  # jurnalga bemor ma'lumoti tushmasin
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)
