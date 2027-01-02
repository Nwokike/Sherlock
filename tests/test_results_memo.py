"""Results-screen memo/keying tests: visible windows reuse cards, footers update."""

from __future__ import annotations

import flet as ft
from flet.components.component import Renderer

import screens.results_screen as results_screen
from core.constants import MODE_EMAIL, MODE_USERNAME
from core.state import state
from services.sherlock_service import SearchProgress, SiteResult
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethods, ControllerMethodsCtx
from tests.flet_tree import walk


def _site(name: str, status: str = "Claimed") -> SiteResult:
    return SiteResult(
        site_name=name,
        url_main="https://x",
        url_user=f"https://x/{name}",
        status=status,
        http_status="200",
    )


def _setup_progress(found=(), not_found=()) -> SearchProgress:
    state.reset_search()
    state.search_mode = MODE_USERNAME
    state.current_username = "alice"
    state.results_tab = 0
    state.sort_results_az = True
    state.enrichment_version = 0
    state.results_filter = ""
    progress = SearchProgress(
        username="alice",
        total_sites=len(found) + len(not_found),
        checked_sites=len(found) + len(not_found),
        found=list(found),
        not_found=list(not_found),
        is_running=False,
    )
    state.username_progress = progress
    state.search_progress = progress
    return progress


def _texts(nodes) -> list[str]:
    return [
        str(node.value)
        for node in nodes
        if isinstance(node, ft.Text) and node.value is not None
    ]


def _tab_labels(node, found=None) -> list[str]:
    if found is None:
        found = []
    if isinstance(node, list):
        for item in node:
            _tab_labels(item, found)
        return found
    if isinstance(node, ft.Tab):
        found.append(str(node.label))
    for attr in ("controls", "content", "tabs"):
        value = getattr(node, attr, None)
        if isinstance(value, list):
            _tab_labels(value, found)
        elif value is not None and not isinstance(value, (str, int, float, bool)):
            _tab_labels(value, found)
    return found


def _render(monkeypatch):
    built: list[str] = []

    def fake_card(*args, **kwargs):
        built.append(kwargs.get("key"))
        return ft.Container(
            key=kwargs.get("key"),
            content=ft.Text(str(kwargs.get("site_name", ""))),
        )

    monkeypatch.setattr(results_screen, "ResultCard", fake_card)
    methods = ControllerMethods()
    renderer = Renderer()
    comp = renderer.render(
        lambda: ControllerMethodsCtx(
            methods, lambda: AppStateCtx(state, lambda: results_screen.ResultsScreen())
        )
    )
    return comp, built


def test_unchanged_visible_window_reuses_cards_and_footer_updates(monkeypatch):
    progress = _setup_progress(found=[_site(f"Site{i:03d}") for i in range(160)])
    comp, built = _render(monkeypatch)
    comp.before_update()
    nodes = list(walk(comp._b))
    assert "Showing 150 of 160 results" in _texts(nodes)
    assert len(built) == 150

    # New rows sort after the visible first 150: cards stay cached, footer moves.
    progress.found.extend(_site(f"Zeta{i:03d}") for i in range(20))
    progress.checked_sites = 180
    state.progress_version += 1
    comp.before_update()
    nodes = list(walk(comp._b))
    assert "Showing 150 of 180 results" in _texts(nodes)
    assert len(built) == 150


def test_entering_visible_window_builds_only_the_new_card_and_keys_stay_unique(
    monkeypatch,
):
    progress = _setup_progress(found=[_site(f"Site{i:03d}") for i in range(160)])
    comp, built = _render(monkeypatch)
    comp.before_update()
    assert len(built) == 150

    new_site = _site("AAA")
    progress.found.append(new_site)
    progress.checked_sites = 161
    state.progress_version += 1
    comp.before_update()

    assert len(built) == 151
    assert built[-1] == results_screen._username_row_key(new_site)
    nodes = list(walk(comp._b))
    card_keys = [
        n.key
        for n in nodes
        if isinstance(n, ft.Container)
        and isinstance(n.key, str)
        and n.key.startswith("u:")
    ]
    assert len(card_keys) == 150
    assert len(set(card_keys)) == 150


def test_duplicate_visible_rows_still_get_unique_keys(monkeypatch):
    duplicate = _site("Dup")
    _setup_progress(found=[duplicate, duplicate, _site("Other")])
    comp, built = _render(monkeypatch)
    comp.before_update()
    assert len(built) == 3
    assert len(set(built)) == 3
    nodes = list(walk(comp._b))
    keys = [
        n.key
        for n in nodes
        if isinstance(n, ft.Container)
        and isinstance(n.key, str)
        and n.key.startswith("u:")
    ]
    assert len(keys) == 3
    assert len(set(keys)) == 3


def test_not_found_tab_ignores_enrichment_version_rebuilds(monkeypatch):
    _setup_progress(not_found=[_site(f"Site{i:03d}", "Available") for i in range(160)])
    state.results_tab = 1
    comp, built = _render(monkeypatch)
    comp.before_update()
    assert len(built) == 150

    state.enrichment_version += 1
    state.progress_version += 1
    comp.before_update()
    assert len(built) == 150


def test_inactive_mode_resolvers_are_not_called(monkeypatch):
    state.reset_search()
    state.search_mode = MODE_EMAIL
    state.email_progress = None
    state.email_results = []
    calls: list[str] = []

    def unexpected_username(*args, **kwargs):
        calls.append("username")
        raise AssertionError("inactive username resolver called")

    def unexpected_phone(*args, **kwargs):
        calls.append("phone")
        raise AssertionError("inactive phone resolver called")

    monkeypatch.setattr(
        results_screen, "_resolve_username_view_data", unexpected_username
    )
    monkeypatch.setattr(results_screen, "_resolve_phone_view_data", unexpected_phone)
    methods = ControllerMethods()
    renderer = Renderer()
    comp = renderer.render(
        lambda: ControllerMethodsCtx(
            methods, lambda: AppStateCtx(state, lambda: results_screen.ResultsScreen())
        )
    )
    comp.before_update()
    assert calls == []


def test_username_mode_skips_phone_resolver(monkeypatch):
    _setup_progress(found=[_site("GitHub")])
    calls: list[str] = []

    def unexpected_phone(*args, **kwargs):
        calls.append("phone")
        raise AssertionError("inactive phone resolver called")

    monkeypatch.setattr(results_screen, "_resolve_phone_view_data", unexpected_phone)
    methods = ControllerMethods()
    renderer = Renderer()
    comp = renderer.render(
        lambda: ControllerMethodsCtx(
            methods, lambda: AppStateCtx(state, lambda: results_screen.ResultsScreen())
        )
    )
    comp.before_update()
    assert calls == []
    assert state.search_mode == MODE_USERNAME


def _email_row(name: str, *, exists: bool, others=None) -> dict:
    return {
        "name": name,
        "domain": f"{name.lower()}.example",
        "method": "register",
        "exists": exists,
        "rateLimit": False,
        "unavailable": False,
        "frequent_rate_limit": False,
        "emailrecovery": None,
        "phoneNumber": None,
        "others": others,
    }


def test_focused_email_same_length_recheck_updates_labels_and_rows(monkeypatch):
    state.reset_search()
    state.search_mode = MODE_EMAIL
    state.email_progress = None
    state.email_results = [
        _email_row("GitHub", exists=False, others={"message": "old"}),
        _email_row("Reddit", exists=False),
    ]
    state.email_results_address = "a@b.co"
    state.email_total_modules = 2
    state.email_only_found = False
    state.results_tab = 1  # Not Found
    built: list = []

    def fake_card(*args, **kwargs):
        built.append(kwargs.get("key"))
        others = kwargs.get("others") or {}
        marker = others.get("message", "") if isinstance(others, dict) else ""
        return ft.Container(
            key=kwargs.get("key"),
            content=ft.Text(
                f"{kwargs.get('site_name', '')}:{kwargs.get('status', '')}:{marker}"
            ),
        )

    monkeypatch.setattr(results_screen, "ResultCard", fake_card)
    methods = ControllerMethods()
    renderer = Renderer()
    comp = renderer.render(
        lambda: ControllerMethodsCtx(
            methods, lambda: AppStateCtx(state, lambda: results_screen.ResultsScreen())
        )
    )
    try:
        comp.before_update()
        texts = _texts(list(walk(comp._b)))
        labels = _tab_labels(comp._b)
        assert "Found (0)" in labels
        assert "Not Found (2)" in labels
        assert any("GitHub:Available:old" in text for text in texts)

        # Focused recheck replaces state.email_results with same-length new rows.
        state.email_results[:] = [
            _email_row("GitHub", exists=True, others={"message": "new"}),
            _email_row("Reddit", exists=False),
        ]
        state.progress_version += 1
        comp.before_update()
        texts = _texts(list(walk(comp._b)))
        labels = _tab_labels(comp._b)
        assert "Found (1)" in labels
        assert "Not Found (1)" in labels
        assert any("Reddit:Available:" in text for text in texts)
        assert not any("GitHub:Available:old" in text for text in texts)

        state.results_tab = 0
        state.progress_version += 1
        comp.before_update()
        texts = _texts(list(walk(comp._b)))
        assert any("GitHub:Claimed:new" in text for text in texts)

        # A focused recheck that changes only the dynamic `others` payload
        # (same status fields) must still refresh the visible card.
        before_build_count = len(built)
        state.email_results[:] = [
            _email_row("GitHub", exists=True, others={"message": "rechecked"}),
            _email_row("Reddit", exists=False),
        ]
        state.progress_version += 1
        comp.before_update()
        texts = _texts(list(walk(comp._b)))
        assert any("GitHub:Claimed:rechecked" in text for text in texts)
        assert not any("GitHub:Claimed:new" in text for text in texts)
        assert len(built) > before_build_count
    finally:
        state.email_results = []
        state.email_progress = None
        state.email_results_address = ""
        state.email_total_modules = 0
        state.results_tab = 0


def test_ad_service_close_clears_native_pool():
    import asyncio

    import components.native_ad as native_ad
    from services.ad_service import AdService
    from tests.test_native_ads import _FakePage

    page = _FakePage(mobile=True)
    native_ad.clear_ad_pool()
    native_ad._POOL[("slot", "small")] = native_ad.build_native_ad(page, size="small")
    assert native_ad._POOL
    asyncio.run(AdService(page).close())
    assert native_ad._POOL == {}
