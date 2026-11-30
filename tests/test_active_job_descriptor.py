"""Per-mode active-job descriptors never erase the other live mode."""

from __future__ import annotations

import asyncio
import json

from core.constants import STORAGE_ACTIVE_JOB
from main import AppController


class _Storage:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value):
        self.data[key] = value

    async def delete(self, key):
        self.data.pop(key, None)


def test_clear_one_mode_keeps_the_other_descriptor(fake_page):
    controller = AppController(fake_page)
    controller.storage = _Storage()

    async def scenario():
        await controller._persist_active_job("username", "alice")
        await controller._persist_active_job("email", "a@b.co")
        await controller._clear_active_job("username")
        email_key = f"{STORAGE_ACTIVE_JOB}_email"
        username_key = f"{STORAGE_ACTIVE_JOB}_username"
        assert username_key not in controller.storage.data
        assert json.loads(controller.storage.data[email_key])["target"] == "a@b.co"
        await controller._clear_active_job()
        assert controller.storage.data == {}

    asyncio.run(scenario())
