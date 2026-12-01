"""Page-scoped binding: reattach bumps the current page, detach stops it."""

from __future__ import annotations

import asyncio

from core.state import state
from services.ui_binding import binding


class _Page:
    def __init__(self):
        self.tasks = []

    def run_task(self, fn, *args):
        task = asyncio.create_task(fn(*args))
        self.tasks.append(task)
        return task


def test_attach_bumps_immediately_and_detach_stops_scheduling():
    async def scenario():
        before = state.progress_version
        page = _Page()
        binding.attach(page)
        await asyncio.sleep(0)
        after_attach = state.progress_version
        assert after_attach > before

        binding.detach()
        await asyncio.sleep(0.05)
        scheduled = len(page.tasks)
        binding.notify()
        await asyncio.sleep(0.05)
        # After detach the page must never be scheduled again; a direct state
        # bump is harmless and will be rendered on the next attach.
        assert len(page.tasks) == scheduled

    asyncio.run(scenario())


def test_old_page_detach_does_not_steal_the_new_binding():
    async def scenario():
        old = _Page()
        new = _Page()
        binding.attach(old)
        binding.attach(new)
        await asyncio.sleep(0)

        # Android may deliver the old page's close after the new page binds.
        binding.detach(old)
        scheduled = len(new.tasks)
        binding.notify()
        await asyncio.sleep(0.05)
        assert len(new.tasks) > scheduled

        binding.detach(new)
        await asyncio.sleep(0.05)
        after = len(new.tasks)
        binding.notify()
        await asyncio.sleep(0.05)
        assert len(new.tasks) == after

    asyncio.run(scenario())


def test_apply_runs_the_mutation_under_the_current_page():
    async def scenario():
        page = _Page()
        binding.attach(page)
        await asyncio.sleep(0)
        applied = []
        binding.apply(lambda: applied.append(1))
        await asyncio.sleep(0.05)
        assert applied == [1]

    asyncio.run(scenario())
