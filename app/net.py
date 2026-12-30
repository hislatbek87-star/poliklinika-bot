"""Telegram bilan aloqa bir lahzaga uzilsa, so'rovni qayta yuboradi."""

import asyncio
import logging
from typing import Any

from aiogram import Bot
from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetUpdates, Response, TelegramMethod

log = logging.getLogger(__name__)
PAUSES = (0.5, 2.0)


class RetryNetwork(BaseRequestMiddleware):
    async def __call__(
        self, make_request: NextRequestMiddlewareType[Any], bot: Bot, method: TelegramMethod[Any]
    ) -> Response[Any]:
        for pause in PAUSES:
            try:
                return await make_request(bot, method)
            except TelegramNetworkError as error:
                cause = getattr(error, "original", None)
                # Javob kutib vaqt tugagan bo'lsa, xabar yetib borgan bo'lishi mumkin: ikki marta yuborilmasin.
                # GetUpdates ni aiogram o'zi qayta so'raydi.
                if isinstance(cause, TimeoutError) or isinstance(method, GetUpdates):
                    raise
                log.warning("%s: %s, retrying", type(method).__name__, type(cause).__name__)
            await asyncio.sleep(pause)
        return await make_request(bot, method)
