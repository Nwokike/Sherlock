"""NativeAd builder and placement tests (banner → native redesign)."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import flet as ft
import flet_ads as fta
from flet.components.component import Component, Renderer

import components.native_ad as native_ad
import screens.history_screen as history_screen
import screens.home_screen as home_screen
import screens.results_screen as results_screen
import screens.settings_screen as settings_screen
import screens.sites_screen as sites_screen
from components.native_ad import build_native_ad
from core.constants import AD_NATIVE_UNIT_ID, MODE_USERNAME
from core.state import state
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethods, ControllerMethodsCtx


class _Platform:
    def __init__(self, mobile: bool):
        self._mobile = mobile

    def is_mobile(self) -> bool:
        return self._mobile


class _FakePage:
    def __init__(self, mobile: bool = True, web: bool = False):
        self.platform = _Platform(mobile)
        self.web = web
        self.services: list = []


def _zero_size(ctrl) -> bool:
    return (
        isinstance(ctrl, ft.Container)
        and ctrl.width == 0
        and ctrl.height == 0
        and ctrl.content is None
    )


def test_native_unit_id_is_production():
    assert AD_NATIVE_UNIT_ID
    assert "3940256099942544" not in AD_NATIVE_UNIT_ID


def test_desktop_web_and_missing_page_are_hidden():
    assert _zero_size(build_native_ad(_FakePage(mobile=False)))
    assert _zero_size(build_native_ad(_FakePage(mobile=True, web=True)))
    assert _zero_size(build_native_ad())


def test_missing_unit_id_or_flet_ads_is_hidden(monkeypatch):
    page = _FakePage(mobile=True)
    monkeypatch.setattr(native_ad, "AD_NATIVE_UNIT_ID", "")
    monkeypatch.setattr(native_ad, "_MISSING_UNIT_LOGGED", False)
    assert _zero_size(build_native_ad(page))

    monkeypatch.setattr(native_ad, "AD_NATIVE_UNIT_ID", "prod-unit")
    monkeypatch.setattr(native_ad, "fta", None)
    assert _zero_size(build_native_ad(page))


def test_medium_builds_theme_matched_ad_without_glass_container():
    wrapper = build_native_ad(_FakePage(mobile=True), size="medium")
    assert isinstance(wrapper, ft.Container)
    assert isinstance(wrapper.content, fta.NativeAd)
    ad = wrapper.content
    assert ad.unit_id == AD_NATIVE_UNIT_ID
    style = ad.template_style
    assert style.template_type == fta.NativeAdTemplateType.MEDIUM
    assert style.bgcolor == ft.Colors.SURFACE_CONTAINER_HIGHEST
    assert style.primary_text_style.color == ft.Colors.ON_SURFACE
    assert style.primary_text_style.size == 15
    assert style.primary_text_style.font_style == fta.NativeAdTemplateFontStyle.BOLD
    assert style.secondary_text_style.color == ft.Colors.ON_SURFACE_VARIANT
    assert style.secondary_text_style.size == 12
    assert style.tertiary_text_style.color == ft.Colors.ON_SURFACE_VARIANT
    assert style.tertiary_text_style.size == 12
    assert style.call_to_action_text_style.color == ft.Colors.ON_PRIMARY
    assert style.call_to_action_text_style.bgcolor == ft.Colors.PRIMARY
    assert style.call_to_action_text_style.size == 12
    # Layout-only wrapper: no card background, border, radius, or blur.
    assert wrapper.alignment == ft.Alignment.CENTER
    assert wrapper.padding is not None
    assert getattr(wrapper, "bgcolor", None) is None
    assert getattr(wrapper, "border", None) is None
    assert getattr(wrapper, "border_radius", None) is None
    assert getattr(wrapper, "blur", None) is None


def test_small_template_and_invalid_size_defaults_to_medium():
    small = build_native_ad(_FakePage(mobile=True), size="small")
    assert small.content.template_style.template_type == fta.NativeAdTemplateType.SMALL
    fallback = build_native_ad(_FakePage(mobile=True), size="large")
    assert (
        fallback.content.template_style.template_type == fta.NativeAdTemplateType.MEDIUM
    )


def test_rebuilt_native_ad_controls_compare_equal():
    """A parent re-render must not re-patch the live NativeAd."""
    page = _FakePage(mobile=True)
    first = build_native_ad(page, size="medium")
    second = build_native_ad(page, size="medium")
    assert first == second
    assert first.content.on_load is second.content.on_load
    assert first.content.on_error is second.content.on_error


def test_load_and_error_callbacks_are_logged(caplog):
    wrapper = build_native_ad(_FakePage(mobile=True), size="small")
    ad = wrapper.content
    with caplog.at_level(logging.INFO, logger=native_ad.logger.name):
        ad.on_load(SimpleNamespace(response_id="resp-1", adapter="adapter-x"))
        ad.on_error(SimpleNamespace(message="no fill", code=3, domain="admob"))
    messages = " | ".join(r.message for r in caplog.records)
    assert "NativeAd(small) loaded" in messages
    assert "resp-1" in messages and "adapter-x" in messages
    assert "NativeAd(small) load error" in messages
    assert "no fill" in messages and "code=3" in messages and "admob" in messages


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


def _record_ads(monkeypatch, module, calls):
    def fake_build_ad(*args, **kwargs):
        calls.append(kwargs.get("size", "medium"))
        return ft.Container(width=0, height=0)

    monkeypatch.setattr(module, "build_native_ad", fake_build_ad)


def test_home_ads_are_medium_then_small(monkeypatch):
    state.search_mode = MODE_USERNAME
    state.scan_depth = "all"
    state.nsfw_enabled = True
    state.recursive_search = False
    state.ignore_exclusions = False
    state.sites_total = 30767
    calls: list[str] = []
    _record_ads(monkeypatch, home_screen, calls)
    _mount_screen(lambda: home_screen.HomeScreen())
    assert calls == ["medium", "small"]


def test_settings_has_eight_alternating_ads(monkeypatch):
    calls: list[str] = []
    _record_ads(monkeypatch, settings_screen, calls)
    _mount_screen(lambda: settings_screen.SettingsScreen())
    assert calls == ["medium", "small"] * 4


def test_pinned_bottom_screens_use_small_ads(monkeypatch):
    for module in (results_screen, sites_screen, history_screen):
        calls: list[str] = []
        _record_ads(monkeypatch, module, calls)
        if module is results_screen:
            state.reset_search()
            state.search_mode = MODE_USERNAME
            state.current_username = "alice"
            _mount_screen(lambda: results_screen.ResultsScreen())
        elif module is sites_screen:
            state.sites_cache = ["GitHub"]
            state.sites_tags_map = {"GitHub": ["coding"]}
            state.sites_total = 1
            state.sites_all_tags = [("coding", 1)]
            state.sites_version += 1
            _mount_screen(lambda: sites_screen.SitesScreen())
        else:
            _mount_screen(lambda: history_screen.HistoryScreen())
        assert calls == ["small"], module.__name__


def test_no_banner_ad_code_remains():
    root = Path(__file__).resolve().parent.parent / "src"
    assert not (root / "components" / "banner_ad.py").exists()
    forbidden = ("build_banner_ad", "AD_BANNER_UNIT_ID", "BannerAd", "banner_ad")
    hits = []
    for path in root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        hits.extend(f"{path.name}:{token}" for token in forbidden if token in source)
    assert hits == []
