"""aiogram shakllari (FSM) uchun ombor: alohida Redis o'rniga shu bazaning o'zi."""

from collections.abc import Mapping
from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StateType, StorageKey

from .models import FormState, Sessions


class DbStorage(BaseStorage):
    def __init__(self, sessions: Sessions) -> None:
        self.sessions = sessions

    @staticmethod
    def _key(key: StorageKey) -> str:
        return f"{key.bot_id}:{key.chat_id}:{key.user_id}:{key.thread_id or 0}:{key.destiny}"

    async def _save(self, key: StorageKey, **values: Any) -> None:
        async with self.sessions() as s:
            row = await s.get(FormState, self._key(key)) or FormState(key=self._key(key), state=None, data={})
            for name, value in values.items():
                setattr(row, name, value)
            if row.state is None and not row.data:
                if row in s:
                    await s.delete(row)
            else:
                s.add(row)
            await s.commit()

    async def _load(self, key: StorageKey) -> FormState | None:
        async with self.sessions() as s:
            return await s.get(FormState, self._key(key))

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        await self._save(key, state=state.state if isinstance(state, State) else state)

    async def get_state(self, key: StorageKey) -> str | None:
        row = await self._load(key)
        return row.state if row else None

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        await self._save(key, data=dict(data))

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        row = await self._load(key)
        return dict(row.data) if row else {}

    async def close(self) -> None:
        pass
