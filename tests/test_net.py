"""Aloqa uzilishi: haqiqiy lokal server ulanishni javobsiz uzadi."""

import asyncio

import pytest
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramNetworkError

from app import net

OK = b'{"ok":true,"result":true}'


async def call(monkeypatch, drops, silent=False):
    """Birinchi `drops` ta so'rov uziladi. Natija va serverga kelgan so'rovlar soni."""
    monkeypatch.setattr(net, "PAUSES", (0, 0))
    hits = 0

    async def serve(reader, writer):
        nonlocal hits
        await reader.readuntil(b"\r\n\r\n")
        hits += 1
        if silent:
            await asyncio.sleep(1)
        elif hits > drops:
            writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(OK) + OK)
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    api = TelegramAPIServer.from_base(f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
    bot = Bot("123456:TEST", session=AiohttpSession(api=api, timeout=0.3))
    bot.session.middleware(net.RetryNetwork())
    try:
        return await bot.send_chat_action(1, "typing"), hits
    except TelegramNetworkError as error:
        return error, hits
    finally:
        await bot.session.close()
        server.close()


@pytest.mark.parametrize("drops", [0, 1, 2])
async def test_short_break_is_invisible(monkeypatch, drops):
    assert await call(monkeypatch, drops) == (True, drops + 1)


async def test_long_break_is_reported(monkeypatch):
    error, hits = await call(monkeypatch, 99)
    assert isinstance(error, TelegramNetworkError) and hits == 3


async def test_timeout_is_not_repeated(monkeypatch):
    error, hits = await call(monkeypatch, 0, silent=True)
    assert isinstance(error, TelegramNetworkError) and hits == 1
