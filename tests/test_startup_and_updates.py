"""Tests for immediate shell startup and always-check update triggers."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import flet as ft
import pytest
from flet.components.component import Component, Renderer

import app_shell as app_shell_module
from app_shell import AppShell
from core.state import state
from main import AppController
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethods, ControllerMethodsCtx


def _mount_shell():
    methods = ControllerMethods()
    renderer = Renderer()
    root = renderer.render(
        lambda: ControllerMethodsCtx(methods, lambda: AppStateCtx(state, AppShell))
    )

    def expand(node):
        if isinstance(node, Component):
            node.before_update()
            if getattr(node, "_b", None) is not None:
                yield from expand(node._b)
        elif isinstance(node, list):
            for item in node:
                yield from expand(item)
        else:
            yield node
            for child in getattr(node, "controls", None) or []:
                yield from expand(child)
            content = getattr(node, "content", None)
            if content is not None:
                yield from expand(content)
            for attr in (
                "actions",
                "leading",
                "trailing",
                "title",
                "subtitle",
                "label",
            ):
                val = getattr(node, attr, None)
                if val is not None:
                    yield from expand(val)

    return list(expand(root))


def _scheduled_update_checks(controller, fake_page):
    return [
        call
        for call in fake_page.render_calls
        if call[0] == "run_task" and call[1] == controller.check_for_updates
    ]


def test_startup_no_longer_exposes_splash_or_gate():
    assert not hasattr(app_shell_module, "_startup_splash")
    assert not hasattr(state, "app_ready")


def test_app_shell_renders_onboarding_immediately_while_sites_load():
    saved = (
        state.is_first_launch,
        state.has_accepted_terms,
        state.is_searching,
        state.pending_view,
        state.sites_cache,
        state.sites_total,
        state.sites_loading,
    )
    try:
        state.is_searching = False
        state.pending_view = None
        state.is_first_launch = True
        state.has_accepted_terms = False
        state.sites_cache = []
        state.sites_total = 0
        state.sites_loading = True

        nodes = _mount_shell()
        assert not [n for n in nodes if isinstance(n, ft.ProgressRing)]
        texts = [
            str(n.value)
            for n in nodes
            if isinstance(n, ft.Text) and n.value is not None
        ]
        assert any("Next" in text or "Get Started" in text for text in texts)
    finally:
        (
            state.is_first_launch,
            state.has_accepted_terms,
            state.is_searching,
            state.pending_view,
            state.sites_cache,
            state.sites_total,
            state.sites_loading,
        ) = saved


def test_preload_sites_is_background_and_handles_success_failure_unavailable(
    fake_page,
):
    controller = AppController(fake_page)
    calls = []
    saved_error = state.sites_error

    async def ok():
        calls.append("load")

    controller.sherlock_service = SimpleNamespace(is_available=True)
    controller._load_and_cache_sites = ok
    try:
        state.sites_error = ""
        asyncio.run(controller._preload_sites())
        assert calls == ["load"]
        assert not hasattr(state, "app_ready")

        async def boom():
            calls.append("boom")
            raise RuntimeError("db load failed")

        controller._load_and_cache_sites = boom
        asyncio.run(controller._preload_sites())
        assert calls == ["load", "boom"]

        async def should_not_run():
            calls.append("should_not_run")

        controller.sherlock_service = SimpleNamespace(is_available=False)
        controller._load_and_cache_sites = should_not_run
        state.sites_error = ""
        asyncio.run(controller._preload_sites())
        assert calls == ["load", "boom"]
        assert "unavailable" in state.sites_error.lower()
    finally:
        state.sites_error = saved_error


@pytest.mark.parametrize(
    "lifecycle_state",
    [ft.AppLifecycleState.RESUME, ft.AppLifecycleState.SHOW],
)
def test_resume_and_show_schedule_an_update_check(fake_page, lifecycle_state):
    controller = AppController(fake_page)
    asyncio.run(controller._on_lifecycle_change(SimpleNamespace(state=lifecycle_state)))
    assert _scheduled_update_checks(controller, fake_page)


@pytest.mark.parametrize(
    "lifecycle_state",
    [
        ft.AppLifecycleState.PAUSE,
        ft.AppLifecycleState.HIDE,
        ft.AppLifecycleState.DETACH,
        ft.AppLifecycleState.INACTIVE,
        ft.AppLifecycleState.RESTART,
    ],
)
def test_background_or_inactive_states_do_not_check_for_updates(
    fake_page, lifecycle_state
):
    controller = AppController(fake_page)
    asyncio.run(controller._on_lifecycle_change(SimpleNamespace(state=lifecycle_state)))
    assert not _scheduled_update_checks(controller, fake_page)


def test_show_then_resume_in_same_foreground_session_checks_once(fake_page):
    controller = AppController(fake_page)
    asyncio.run(
        controller._on_lifecycle_change(
            SimpleNamespace(state=ft.AppLifecycleState.SHOW)
        )
    )
    assert len(_scheduled_update_checks(controller, fake_page)) == 1

    fake_page._render_calls.clear()
    asyncio.run(
        controller._on_lifecycle_change(
            SimpleNamespace(state=ft.AppLifecycleState.RESUME)
        )
    )
    assert not _scheduled_update_checks(controller, fake_page)


def test_real_background_return_checks_again(fake_page):
    controller = AppController(fake_page)
    asyncio.run(
        controller._on_lifecycle_change(
            SimpleNamespace(state=ft.AppLifecycleState.RESUME)
        )
    )
    assert len(_scheduled_update_checks(controller, fake_page)) == 1

    fake_page._render_calls.clear()
    asyncio.run(
        controller._on_lifecycle_change(
            SimpleNamespace(state=ft.AppLifecycleState.PAUSE)
        )
    )
    asyncio.run(
        controller._on_lifecycle_change(
            SimpleNamespace(state=ft.AppLifecycleState.RESUME)
        )
    )
    assert len(_scheduled_update_checks(controller, fake_page)) == 1


def test_inflight_update_check_skips_duplicate_trigger(fake_page):
    controller = AppController(fake_page)

    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()
        calls = []

        class SlowUpdateService:
            async def check_for_update(self):
                calls.append(1)
                started.set()
                await release.wait()
                return None

        controller.update_service = SlowUpdateService()
        first = asyncio.create_task(controller.check_for_updates())
        await started.wait()
        await controller.check_for_updates()
        assert len(calls) == 1
        release.set()
        await first
        assert controller._update_check_running is False

    asyncio.run(scenario())


def test_connectivity_restore_schedules_update_check(fake_page):
    controller = AppController(fake_page)
    saved = state.is_online
    try:
        state.is_online = False
        controller._on_connectivity_change(
            SimpleNamespace(connectivity=[ft.ConnectivityType.WIFI])
        )
        assert state.is_online is True
        assert _scheduled_update_checks(controller, fake_page)

        fake_page._render_calls.clear()
        controller._on_connectivity_change(
            SimpleNamespace(connectivity=[ft.ConnectivityType.NONE])
        )
        assert state.is_online is False
        assert not _scheduled_update_checks(controller, fake_page)

        fake_page._render_calls.clear()
        state.is_online = True
        controller._on_connectivity_change(
            SimpleNamespace(connectivity=[ft.ConnectivityType.MOBILE])
        )
        assert state.is_online is True
        assert not _scheduled_update_checks(controller, fake_page)
    finally:
        state.is_online = saved
