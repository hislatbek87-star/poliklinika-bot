"""Botning o'zi (python -m app.main) tarmoqsiz ishga tushadi va toza to'xtaydi."""

import os
import subprocess
import sys

SCRIPT = """
import asyncio
from aiogram import Bot, Dispatcher
import app.main as main

async def commands(self, commands, **kw):
    print("commands", len(commands))

async def polling(self, bot, allowed_updates, **kw):
    await asyncio.sleep(0.5)  # fon ishlari bir marta aylanib chiqsin
    print("polling", sorted(allowed_updates))

Bot.set_my_commands, Dispatcher.start_polling = commands, polling
asyncio.run(main.run())
"""


def start(tmp_path, *args, **env):
    url = f"sqlite+aiosqlite:///{(tmp_path / 'bot.db').as_posix()}"
    env = {**os.environ, "BOT_TOKEN": "", "DATABASE_URL": url, "PYTHONIOENCODING": "utf-8", **env}
    return subprocess.run(
        [sys.executable, *args], env=env, capture_output=True, text=True, encoding="utf-8", timeout=60
    )


def test_starts_and_stops(tmp_path):
    for _ in range(2):  # ikkinchi marta tayyor baza bilan
        done = start(tmp_path, "-c", SCRIPT, BOT_TOKEN="123456:TEST")
        assert done.returncode == 0, done.stderr
        assert "commands 5" in done.stdout and "polling ['callback_query', 'message']" in done.stdout
        assert "ERROR" not in done.stderr, done.stderr


def test_missing_token_and_config_are_explained(tmp_path):
    done = start(tmp_path, "-m", "app.main")
    assert done.returncode == 1 and "BOT_TOKEN yo'q" in done.stderr
    done = start(tmp_path, "-m", "app.main", BOT_TOKEN="123456:TEST", CLINIC_FILE="yoq.yaml")
    assert done.returncode == 1 and "yoq.yaml" in done.stderr and "Traceback" not in done.stderr
