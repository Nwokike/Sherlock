"""NativeAd builder and placement tests (banner → native redesign)."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import flet as ft
import flet_ads as fta
import pytest
from flet.components.component import Component, Renderer

import components.native_ad as native_ad
import screens.history_screen as history_screen
import screens.home_screen as home_screen
import screens.results_screen as results_screen
import screens.settings_screen as settings_screen
import screens.sites_screen as sites_screen
from components.native_ad import build_native_ad, insert_list_ads, pooled_native_ad
from core.constants import (
    AD_HISTORY_EVERY,
    AD_LIST_EVERY,
    AD_NATIVE_UNIT_ID,
    MODE_USERNAME,
)
from core.state import state
from services.sherlock_service import SearchProgress, SiteResult
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethods, ControllerMethodsCtx


@pytest.fixture(autouse=True)
def _clear_native_ad_pool():
    native_ad.clear_ad_pool()
    yield
    native_ad.clear_ad_pool()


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


def test_pooled_native_ad_reuses_slot_and_clears():
    page = _FakePage(mobile=True)
    first = pooled_native_ad("sites-0", page, size="small")
    again = pooled_native_ad("sites-0", page, size="small")
    assert first is again
    other_size = pooled_native_ad("sites-0", page, size="medium")
    other_slot = pooled_native_ad("sites-1", page, size="small")
    assert other_size is not first
    assert other_slot is not first
    native_ad.clear_ad_pool()
    fresh = pooled_native_ad("sites-0", page, size="small")
    assert fresh is not first


def _ad_positions_and_sizes(rows, output):
    """Return (1-based item positions after which ads sit, ad template types)."""
    positions: list[int] = []
    types: list = []
    items_seen = 0
    row_ids = {id(row) for row in rows}
    for control in output:
        if id(control) in row_ids:
            items_seen += 1
            continue
        assert isinstance(control, ft.Container)
        assert isinstance(control.content, fta.NativeAd)
        positions.append(items_seen)
        types.append(control.content.template_style.template_type)
    return positions, types


def test_insert_list_ads_matches_ddgs_cadence_and_alternates_from_small():
    page = _FakePage(mobile=True)
    small = fta.NativeAdTemplateType.SMALL
    medium = fta.NativeAdTemplateType.MEDIUM

    assert insert_list_ads([], slot_prefix="empty", page=page) == []

    expectations = [
        (1, AD_LIST_EVERY, [1], [small]),
        (5, AD_LIST_EVERY, [5], [small]),
        (10, AD_LIST_EVERY, [10], [small]),
        (11, AD_LIST_EVERY, [10, 11], [small, medium]),
        (12, AD_LIST_EVERY, [10, 12], [small, medium]),
        (20, AD_LIST_EVERY, [10, 20], [small, medium]),
        (21, AD_LIST_EVERY, [10, 20, 21], [small, medium, small]),
        (1, AD_HISTORY_EVERY, [1], [small]),
        (3, AD_HISTORY_EVERY, [3], [small]),
        (5, AD_HISTORY_EVERY, [5], [small]),
        (6, AD_HISTORY_EVERY, [5, 6], [small, medium]),
        (10, AD_HISTORY_EVERY, [5, 10], [small, medium]),
        (12, AD_HISTORY_EVERY, [5, 10, 12], [small, medium, small]),
    ]
    for count, every, positions, types in expectations:
        rows = [ft.Text(f"row-{i}") for i in range(count)]
        output = insert_list_ads(
            rows,
            slot_prefix=f"rows-{every}-{count}",
            every=every,
            page=page,
        )
        got_positions, got_types = _ad_positions_and_sizes(rows, output)
        assert got_positions == positions, (count, every)
        assert got_types == types, (count, every)


def test_unavailable_mobile_ad_is_not_pooled(monkeypatch):
    page = _FakePage(mobile=True)
    monkeypatch.setattr(native_ad, "AD_NATIVE_UNIT_ID", "")
    out = pooled_native_ad("missing-unit", page, size="small")
    assert _zero_size(out)
    assert native_ad._POOL == {}

    monkeypatch.setattr(native_ad, "AD_NATIVE_UNIT_ID", AD_NATIVE_UNIT_ID)
    monkeypatch.setattr(native_ad, "fta", None)
    out = pooled_native_ad("no-fta", page, size="small")
    assert _zero_size(out)
    assert native_ad._POOL == {}


def test_insert_list_ads_stays_hidden_on_desktop():
    page = _FakePage(mobile=False)
    rows = [ft.Text("x") for _ in range(11)]
    output = insert_list_ads(rows, slot_prefix="desktop", page=page)
    ads = [c for c in output if isinstance(c, ft.Container)]
    assert len(ads) == 2
    assert all(_zero_size(ad) for ad in ads)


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


def _record_pooled_ads(monkeypatch, calls):
    def fake_pooled(slot, page=None, *, size="small"):
        calls.append((slot, size))
        return ft.Container(width=0, height=0, key=f"test-ad:{slot}")

    monkeypatch.setattr(native_ad, "pooled_native_ad", fake_pooled)


def _set_username_results(count: int):
    state.reset_search()
    state.search_mode = MODE_USERNAME
    state.current_username = "alice"
    found = [
        SiteResult(
            site_name=f"Site{i:02d}",
            url_main="https://x",
            url_user=f"https://x/{i}",
            status="Claimed",
            http_status="200",
        )
        for i in range(count)
    ]
    progress = SearchProgress(
        username="alice",
        total_sites=count,
        checked_sites=count,
        found=found,
        is_running=False,
    )
    state.username_progress = progress
    state.search_progress = progress
    state.results_tab = 0


def _set_sites_cache(names: list[str]):
    state.sites_cache = names
    state.sites_tags_map = {name: ["coding"] for name in names}
    state.sites_tag_index = {"coding": list(names)}
    state.sites_popular = list(names)
    state.sites_all_tags = [("coding", len(names))]
    state.sites_total = len(names)
    state.sites_version += 1
    state.sites_loading = False
    state.sites_error = ""


def _history_entries(count: int):
    return [
        {
            "query": f"user{i}",
            "mode": MODE_USERNAME,
            "found": 1,
            "total": 5,
            "timestamp": "01 Jan 2027",
        }
        for i in range(count)
    ]


def test_results_inline_ads_every_10_small_medium_alternation(monkeypatch):
    _set_username_results(21)
    calls: list[tuple[str, str]] = []
    _record_pooled_ads(monkeypatch, calls)
    _mount_screen(lambda: results_screen.ResultsScreen())
    assert calls == [
        ("results-u-0-0", "small"),
        ("results-u-0-1", "medium"),
        ("results-u-0-2", "small"),
    ]


def test_results_short_list_gets_one_inline_ad(monkeypatch):
    _set_username_results(5)
    calls: list[tuple[str, str]] = []
    _record_pooled_ads(monkeypatch, calls)
    _mount_screen(lambda: results_screen.ResultsScreen())
    assert calls == [("results-u-0-0", "small")]


def test_results_empty_keeps_one_pinned_small_ad(monkeypatch):
    state.reset_search()
    state.search_mode = MODE_USERNAME
    state.current_username = "alice"
    pinned: list[str] = []
    inline: list[tuple[str, str]] = []
    _record_ads(monkeypatch, results_screen, pinned)
    _record_pooled_ads(monkeypatch, inline)
    _mount_screen(lambda: results_screen.ResultsScreen())
    assert pinned == ["small"]
    assert inline == []


def test_sites_inline_ads_every_10_small_medium_alternation(monkeypatch):
    _set_sites_cache([f"Site{i:02d}" for i in range(21)])
    calls: list[tuple[str, str]] = []
    _record_pooled_ads(monkeypatch, calls)
    _mount_screen(lambda: sites_screen.SitesScreen())
    assert calls == [
        ("sites-0", "small"),
        ("sites-1", "medium"),
        ("sites-2", "small"),
    ]


def test_sites_short_list_gets_one_inline_ad(monkeypatch):
    _set_sites_cache(["GitHub"])
    calls: list[tuple[str, str]] = []
    _record_pooled_ads(monkeypatch, calls)
    _mount_screen(lambda: sites_screen.SitesScreen())
    assert calls == [("sites-0", "small")]


def test_sites_empty_keeps_one_pinned_small_ad(monkeypatch):
    _set_sites_cache([])
    state.sites_loading = True
    pinned: list[str] = []
    inline: list[tuple[str, str]] = []
    _record_ads(monkeypatch, sites_screen, pinned)
    _record_pooled_ads(monkeypatch, inline)
    _mount_screen(lambda: sites_screen.SitesScreen())
    assert pinned == ["small"]
    assert inline == []


def test_history_matches_ddgs_every_5_cadence(monkeypatch):
    try:
        state.history = _history_entries(12)
        calls: list[tuple[str, str]] = []
        _record_pooled_ads(monkeypatch, calls)
        _mount_screen(lambda: history_screen.HistoryScreen())
        assert calls == [
            ("history-0", "small"),
            ("history-1", "medium"),
            ("history-2", "small"),
        ]

        state.history = _history_entries(6)
        calls = []
        _record_pooled_ads(monkeypatch, calls)
        _mount_screen(lambda: history_screen.HistoryScreen())
        assert calls == [("history-0", "small"), ("history-1", "medium")]

        state.history = _history_entries(3)
        calls = []
        _record_pooled_ads(monkeypatch, calls)
        _mount_screen(lambda: history_screen.HistoryScreen())
        assert calls == [("history-0", "small")]
    finally:
        state.history = []


def test_history_empty_keeps_one_pinned_small_ad(monkeypatch):
    state.history = []
    pinned: list[str] = []
    inline: list[tuple[str, str]] = []
    _record_ads(monkeypatch, history_screen, pinned)
    _record_pooled_ads(monkeypatch, inline)
    _mount_screen(lambda: history_screen.HistoryScreen())
    assert pinned == ["small"]
    assert inline == []


def test_no_banner_ad_code_remains():
    root = Path(__file__).resolve().parent.parent / "src"
    assert not (root / "components" / "banner_ad.py").exists()
    forbidden = ("build_banner_ad", "AD_BANNER_UNIT_ID", "BannerAd", "banner_ad")
    hits = []
    for path in root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        hits.extend(f"{path.name}:{token}" for token in forbidden if token in source)
    assert hits == []
