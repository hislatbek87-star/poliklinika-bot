"""Xodim huquqi: raqam mos kelishi yetarli emas, rahbar ham tasdiqlaydi (raqam boshqa odamga o'tgan bo'lishi mumkin)."""

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import clock
from .models import ADMIN, Staff, StaffRequest, User


async def admins(s: AsyncSession, besides: int = 0) -> list[int]:
    found = await s.scalars(
        select(Staff.telegram_id).where(
            Staff.role == ADMIN, Staff.telegram_id.is_not(None), Staff.telegram_id != besides
        )
    )
    return list(found)


async def link_or_request(s: AsyncSession, person: Staff, user_id: int, again: bool = False) -> bool:
    """Botda hali rahbar bo'lmasa, birinchi rahbar darhol ulanadi. Qolganlar tasdiq kutadi.

    `again` — odam raqamini hozir qaytadan tasdiqladi: avval rad etilgan bo'lsa ham yangi so'rov ochiladi.
    """
    if person.role == ADMIN and not await admins(s):
        person.telegram_id = user_id
        await s.execute(delete(StaffRequest).where(StaffRequest.staff_id == person.id))
        return True
    old = await s.scalar(select(StaffRequest).where(StaffRequest.staff_id == person.id))
    if old and old.telegram_id == user_id and not again:
        return False
    await s.execute(delete(StaffRequest).where(StaffRequest.staff_id == person.id))
    s.add(StaffRequest(staff_id=person.id, telegram_id=user_id, created_at=clock.now()))
    return False


async def approve(s: AsyncSession, request_id: int) -> Staff | None:
    """So'rovni bajaradi. Eskirgan bo'lsa (raqam yoki akkaunt o'zgargan) None."""
    request = await s.get(StaffRequest, request_id, populate_existing=True)
    if not request:
        return None
    person, user = await s.get(Staff, request.staff_id), await s.get(User, request.telegram_id)
    taken = await s.scalar(select(Staff.id).where(Staff.telegram_id == request.telegram_id))
    claimed = await s.execute(delete(StaffRequest).where(StaffRequest.id == request_id))
    good = claimed.rowcount and person and user and user.phone == person.phone and not taken
    if good and person.telegram_id is None:
        person.telegram_id = user.id
    else:
        person = None
    await s.commit()
    return person
