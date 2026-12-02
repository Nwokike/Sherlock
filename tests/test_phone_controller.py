"""Phone mode through the controller: state, history/cache, and completion."""

from __future__ import annotations

import asyncio

from core.state import state
from main import AppController
from services.phone_service import PhoneResult, PhoneSearchProgress, build_metadata


class _FakePhoneService:
    is_available = True

    def __init__(self):
        self.calls = []

    async def search(
        self,
        raw,
        *,
        region=None,
        progress=None,
        on_progress=None,
        **kwargs,
    ):
        self.calls.append((raw, region, kwargs))
        result = progress or PhoneSearchProgress(raw, region)
        result.metadata = build_metadata(raw, region)
        result.phone = result.metadata.e164
        result.total = 2
        result.checked = 2
        result.results = [
            PhoneResult("Facebook", "Social", "Claimed", result.phone),
            PhoneResult("Amazon", "Shopping", "Available", result.phone),
        ]
        result.is_running = False
        if on_progress is not None:
            on_progress(result)
        return result


def test_phone_controller_runs_and_updates_state(fake_page):
    controller = AppController(fake_page)
    fake = _FakePhoneService()
    controller.phone_service = fake
    controller.notifications = None
    controller.ad_service = None
    state.is_online = True
    state.phone_timeout = 25
    state.phone_concurrency = 2
    state.phone_allow_loud = True
    state.phone_categories = ["SOCIAL"]
    state.phone_modules = ["facebook"]

    asyncio.run(controller.start_phone_search("+2348031234567", region="NG"))

    assert len(fake.calls) == 1
    raw, region, kwargs = fake.calls[0]
    assert (raw, region) == ("+2348031234567", "NG")
    assert kwargs["timeout"] == 25.0
    assert kwargs["concurrency"] == 2
    assert kwargs["allow_loud"] is True
    assert kwargs["categories"] == ["SOCIAL"]
    assert kwargs["modules"] == ["facebook"]
    assert state.phone_current == "+2348031234567"
    assert state.phone_searching is False
    assert state.phone_progress is not None
    assert len(state.phone_progress.results) == 2
    assert state.phone_progress.metadata.carrier == "MTN"
    assert controller.phone_service is fake


def test_stale_phone_progress_cannot_replace_a_new_run(fake_page):
    controller = AppController(fake_page)
    target = "+2348031234567"
    current = PhoneSearchProgress(target, "NG")
    stale = PhoneSearchProgress(target, "NG")
    state.phone_current = target
    state.phone_progress = current

    asyncio.run(controller._apply_progress(stale))

    assert state.phone_progress is current


def test_empty_scope_shows_the_real_error_not_invalid_phone(fake_page):
    class _ScopeFailingService:
        is_available = True

        async def search(self, *_args, **_kwargs):
            raise RuntimeError(
                "No phonsint phone validators match the selected scope in this build."
            )

    controller = AppController(fake_page)
    controller.phone_service = _ScopeFailingService()
    controller.notifications = None
    controller.ad_service = None
    state.is_online = True
    state.phone_categories = ["AUTH"]
    state.phone_modules = ["facebook"]
    messages = []
    controller._show_snack = lambda message, **_kwargs: messages.append(message)

    asyncio.run(controller.start_phone_search("+2348031234567", region="NG"))

    assert messages == [
        "No phonsint phone validators match the selected scope in this build."
    ]
