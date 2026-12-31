"""Flet 1.2.3 compatibility tests: segment sets, SearchBar blur, back."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import flet as ft
from flet.components.component import Component, Renderer

import screens.settings_screen as settings_screen
from core.state import state
from screens.home_screen import _blur_search_control
from screens.settings_screen import SettingsScreen, _selected_segment
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethods, ControllerMethodsCtx


def _mount_screen(comp_fn):
    methods = ControllerMethods()
    renderer = Renderer()
    root_comp = renderer.render(
        lambda: ControllerMethodsCtx(methods, lambda: AppStateCtx(state, comp_fn))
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
            for ch in getattr(node, "controls", None) or []:
                yield from expand(ch)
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
                "segments",
            ):
                val = getattr(node, attr, None)
                if val is not None:
                    yield from expand(val)

    return list(expand(root_comp))


def test_selected_segment_accepts_flet_1_1_and_1_2_shapes():
    assert _selected_segment(SimpleNamespace(selected={"2"}), "0") == "2"
    assert _selected_segment(SimpleNamespace(selected=["async"]), "threaded") == "async"
    assert _selected_segment(SimpleNamespace(selected="full"), "basic") == "full"
    assert _selected_segment(SimpleNamespace(selected=set()), "fallback") == "fallback"
    assert _selected_segment(SimpleNamespace(selected=None), "fallback") == "fallback"
    assert _selected_segment(SimpleNamespace(), "fallback") == "fallback"


def test_settings_segment_handlers_accept_set_valued_selection(monkeypatch):
    old_retries = state.retries
    old_dns = state.dns_resolver
    old_enrichment = state.enrichment_mode
    try:
        state.retries = 0
        state.dns_resolver = "threaded"
        state.enrichment_mode = "full"
        nodes = _mount_screen(lambda: SettingsScreen())
        buttons = [n for n in nodes if isinstance(n, ft.SegmentedButton)]
        by_values = {
            frozenset(str(segment.value) for segment in button.segments): button
            for button in buttons
        }

        class FakeAsync:
            @staticmethod
            def create_task(coro):
                coro.close()

        monkeypatch.setattr(settings_screen, "asyncio", FakeAsync)

        retries = by_values[frozenset({"0", "1", "2", "3"})]
        retries.selected = {"2"}
        retries.on_change(SimpleNamespace(control=retries))
        assert state.retries == 2

        dns = by_values[frozenset({"async", "threaded"})]
        dns.selected = {"async"}
        dns.on_change(SimpleNamespace(control=dns))
        assert state.dns_resolver == "async"

        enrichment = by_values[frozenset({"basic", "full"})]
        enrichment.selected = {"basic"}
        enrichment.on_change(SimpleNamespace(control=enrichment))
        assert state.enrichment_mode == "basic"
    finally:
        state.retries = old_retries
        state.dns_resolver = old_dns
        state.enrichment_mode = old_enrichment


def test_search_bar_blur_is_scheduled_on_the_running_loop():
    calls = []

    class FakeSearchBar:
        async def blur(self):
            calls.append("blurred")

    async def scenario():
        control = FakeSearchBar()
        assert _blur_search_control(control) is True
        await asyncio.sleep(0)
        assert calls == ["blurred"]

    asyncio.run(scenario())


def test_search_bar_blur_without_loop_or_method_is_safe():
    assert _blur_search_control(SimpleNamespace()) is False
    assert _blur_search_control(SimpleNamespace(blur=lambda: None)) is False


def test_search_bar_blur_failure_is_logged_not_raised(caplog):
    class FailingSearchBar:
        async def blur(self):
            raise RuntimeError("control detached")

    async def scenario():
        assert _blur_search_control(FailingSearchBar()) is True
        await asyncio.sleep(0.01)

    with caplog.at_level(logging.DEBUG, logger="HomeScreen"):
        asyncio.run(scenario())
    assert any("SearchBar.blur failed" in r.message for r in caplog.records)


def test_home_search_bar_requests_search_keyboard_action():
    import screens.home_screen as home_screen
    from core.constants import MODE_USERNAME

    saved = (
        state.search_mode,
        state.scan_depth,
        state.nsfw_enabled,
        state.recursive_search,
        state.ignore_exclusions,
        state.sites_total,
    )
    try:
        state.search_mode = MODE_USERNAME
        state.scan_depth = "all"
        state.nsfw_enabled = True
        state.recursive_search = False
        state.ignore_exclusions = False
        state.sites_total = 30767
        nodes = _mount_screen(lambda: home_screen.HomeScreen())
        bars = [n for n in nodes if isinstance(n, ft.SearchBar)]
        assert bars
        assert bars[0].text_input_action == ft.TextInputAction.SEARCH
    finally:
        (
            state.search_mode,
            state.scan_depth,
            state.nsfw_enabled,
            state.recursive_search,
            state.ignore_exclusions,
            state.sites_total,
        ) = saved
