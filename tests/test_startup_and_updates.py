"""Tests for the 2.6.1 startup splash gate and always-check update triggers."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import flet as ft
import pytest
from flet.components.component import Component, Renderer

from app_shell import AppShell, _startup_splash
from components.brand_icon import app_icon_svg
from core.state import state
from core.theme import AppColors
from main import AppController
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethods, ControllerMethodsCtx
from tests.flet_tree import walk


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


def test_startup_splash_is_brand_svg_icon_and_spinner_only():
    dark = SimpleNamespace(
        theme_mode=ft.ThemeMode.DARK,
        platform_brightness=ft.Brightness.LIGHT,
    )
    nodes = list(walk(_startup_splash(dark)))
    images = [n for n in nodes if isinstance(n, ft.Image)]
    rings = [n for n in nodes if isinstance(n, ft.ProgressRing)]

    assert len(images) == 1
    assert images[0].src == app_icon_svg()
    assert images[0].src.lstrip().startswith(b"<")
    assert images[0].color == ft.Colors.WHITE
    assert images[0].color_blend_mode == ft.BlendMode.SRC_IN
    assert len(rings) == 1
    assert rings[0].color == AppColors.PRIMARY
    assert not [n for n in nodes if isinstance(n, ft.Text)]
    assert isinstance(nodes[0], ft.Container)
    assert nodes[0].expand is True
    assert nodes[0].bgcolor == AppColors.DARK_BG_1

    light = SimpleNamespace(
        theme_mode=ft.ThemeMode.LIGHT,
        platform_brightness=ft.Brightness.LIGHT,
    )
    light_nodes = list(walk(_startup_splash(light)))
    light_image = next(n for n in light_nodes if isinstance(n, ft.Image))
    assert light_image.color is None
    assert light_image.color_blend_mode is None
    assert light_nodes[0].bgcolor == AppColors.LIGHT_BG


def test_app_shell_shows_splash_until_app_ready_then_onboarding():
    saved = (
        state.app_ready,
        state.is_first_launch,
        state.has_accepted_terms,
        state.is_searching,
        state.pending_view,
    )
    try:
        state.is_searching = False
        state.pending_view = None
        state.is_first_launch = True
        state.has_accepted_terms = False

        state.app_ready = False
        splash_nodes = _mount_shell()
        assert sum(isinstance(n, ft.ProgressRing) for n in splash_nodes) == 1
        assert sum(isinstance(n, ft.Image) for n in splash_nodes) == 1
        splash_texts = [
            str(n.value)
            for n in splash_nodes
            if isinstance(n, ft.Text) and n.value is not None
        ]
        assert splash_texts == []

        state.app_ready = True
        onboarding_nodes = _mount_shell()
        assert not [n for n in onboarding_nodes if isinstance(n, ft.ProgressRing)]
        onboarding_texts = [
            str(n.value)
            for n in onboarding_nodes
            if isinstance(n, ft.Text) and n.value is not None
        ]
        assert any("Next" in text or "Get Started" in text for text in onboarding_texts)
    finally:
        (
            state.app_ready,
            state.is_first_launch,
            state.has_accepted_terms,
            state.is_searching,
            state.pending_view,
        ) = saved


def test_startup_load_sites_releases_splash_on_success_and_failure(fake_page):
    controller = AppController(fake_page)
    saved = state.app_ready
    calls = []

    try:

        async def ok():
            calls.append("load")

        controller.sherlock_service = SimpleNamespace(is_available=True)
        controller._load_and_cache_sites = ok
        state.app_ready = False
        asyncio.run(controller._startup_load_sites())
        assert calls == ["load"]
        assert state.app_ready is True

        async def boom():
            calls.append("boom")
            raise RuntimeError("db load failed")

        controller._load_and_cache_sites = boom
        state.app_ready = False
        asyncio.run(controller._startup_load_sites())
        assert calls == ["load", "boom"]
        assert state.app_ready is True

        async def should_not_run():
            calls.append("should_not_run")

        controller.sherlock_service = SimpleNamespace(is_available=False)
        controller._load_and_cache_sites = should_not_run
        state.app_ready = False
        asyncio.run(controller._startup_load_sites())
        assert calls == ["load", "boom"]
        assert state.app_ready is True
    finally:
        state.app_ready = saved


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
