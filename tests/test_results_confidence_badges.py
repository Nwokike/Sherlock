"""Results tabs: status chips only where they add information, confidence explained."""

from __future__ import annotations

import flet as ft
from flet.components.component import Component, Renderer

from core.constants import MODE_EMAIL, MODE_PHONE, MODE_USERNAME
from core.state import state
from screens.results_screen import ResultsScreen
from services.phone_service import PhoneResult, PhoneSearchProgress
from services.sherlock_service import SearchProgress, SiteResult
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethods, ControllerMethodsCtx


def _mount():
    methods = ControllerMethods()
    renderer = Renderer()
    root = renderer.render(
        lambda: ControllerMethodsCtx(methods, lambda: AppStateCtx(state, ResultsScreen))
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
                value = getattr(node, attr, None)
                if value is not None:
                    yield from expand(value)

    return list(expand(root))


def _texts(nodes) -> list[str]:
    return [
        str(node.value)
        for node in nodes
        if isinstance(node, ft.Text) and node.value is not None
    ]


def _username_progress(found=(), not_found=(), errors=()) -> SearchProgress:
    state.reset_search()
    state.search_mode = MODE_USERNAME
    state.current_username = "alice"
    state.sort_results_az = True
    progress = SearchProgress(
        username="alice",
        total_sites=len(found) + len(not_found) + len(errors),
        checked_sites=len(found) + len(not_found) + len(errors),
        found=list(found),
        not_found=list(not_found),
        errors=list(errors),
        is_running=False,
    )
    state.username_progress = progress
    state.search_progress = progress
    return progress


def _site(name: str, status: str = "Claimed", **kwargs) -> SiteResult:
    return SiteResult(
        site_name=name,
        url_main=f"https://{name.lower()}.example",
        url_user=f"https://{name.lower()}.example/alice" if status == "Claimed" else "",
        status=status,
        http_status="200",
        **kwargs,
    )


def test_found_tab_hides_repeated_claimed_chip_and_shows_confidence_badge():
    _username_progress(found=[_site("GitHub", confidence="medium")])
    state.results_tab = 0
    nodes = _mount()
    texts = _texts(nodes)
    assert "CONFIDENCE" in texts
    assert "MEDIUM" in texts
    assert "Claimed" not in texts
    assert any(
        isinstance(node, ft.IconButton)
        and node.tooltip == "What do confidence levels mean?"
        for node in nodes
    )


def test_not_found_tab_hides_repeated_available_chip():
    _username_progress(not_found=[_site("Reddit", status="Available")])
    state.results_tab = 1
    texts = _texts(_mount())
    assert "Available" not in texts


def test_errors_tab_keeps_mixed_waf_error_status_chips():
    _username_progress(
        errors=[
            _site(
                "Blocked",
                status="WAF",
                error_type="Bot protection",
                badge="bot",
            ),
            _site(
                "Timeout",
                status="Error",
                error_type="Connection failure",
                badge="error",
            ),
        ]
    )
    state.results_tab = 2
    texts = _texts(_mount())
    assert "WAF BLOCKED" in texts
    assert "Error" in texts


def _email_row(name: str, *, exists=False, rate_limit=False) -> dict:
    return {
        "name": name,
        "domain": f"{name.lower()}.example",
        "method": "",
        "exists": exists,
        "rateLimit": rate_limit,
        "unavailable": False,
        "frequent_rate_limit": False,
        "emailrecovery": None,
        "phoneNumber": None,
        "others": None,
    }


def test_email_tabs_hide_status_chips_and_confidence_help_icon():
    state.reset_search()
    state.search_mode = MODE_EMAIL
    state.email_progress = None
    state.email_results_address = "a@b.co"
    try:
        state.email_results = [_email_row("GitHub", exists=True)]
        state.results_tab = 0
        nodes = _mount()
        texts = _texts(nodes)
        assert "Claimed" not in texts
        assert "CONFIDENCE" not in texts
        assert not any(
            isinstance(node, ft.IconButton)
            and node.tooltip == "What do confidence levels mean?"
            for node in nodes
        )

        state.email_results = [_email_row("Reddit")]
        state.results_tab = 1
        assert "Available" not in _texts(_mount())

        state.email_results = [_email_row("RateSite", rate_limit=True)]
        state.results_tab = 2
        assert "Error" not in _texts(_mount())
    finally:
        state.email_results = []
        state.results_tab = 0


def test_phone_tabs_hide_status_chips():
    state.reset_search()
    state.search_mode = MODE_PHONE
    progress = PhoneSearchProgress("+2348031234567", "NG")
    progress.total = 4
    progress.checked = 4
    progress.results = [
        PhoneResult("Facebook", "Social", "Claimed", progress.phone),
        PhoneResult("Amazon", "Shopping", "Available", progress.phone),
        PhoneResult("Instagram", "Social", "Error", progress.phone, reason="blocked"),
        PhoneResult("Zoho", "Crm", "Skipped", progress.phone, reason="not applicable"),
    ]
    state.phone_progress = progress
    state.search_progress = progress
    expected_hidden = ["Claimed", "Available", "Error"]
    for tab, hidden in enumerate(expected_hidden):
        state.results_tab = tab
        texts = _texts(_mount())
        assert hidden not in texts
    # "Skipped" is also the stat-card label, so a hidden row chip leaves one.
    state.results_tab = 3
    assert _texts(_mount()).count("Skipped") == 1
    state.results_tab = 0
