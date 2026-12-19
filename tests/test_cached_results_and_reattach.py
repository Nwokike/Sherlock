"""Tests for persistent results cache, instant history loading, and scan re-attachment."""

import asyncio
from unittest.mock import MagicMock

from components.active_scan_banner import ActiveScanBanner
from core.constants import MODE_EMAIL, MODE_PHONE, MODE_USERNAME
from core.state import state
from main import AppController
from services.email_service import EmailSearchProgress
from services.job_registry import registry
from services.phone_service import PhoneResult, PhoneSearchProgress, build_metadata
from services.sherlock_service import SearchProgress


def test_active_scan_banner_component():
    clicked = []
    banner = ActiveScanBanner(
        target_query="torvalds",
        search_mode=MODE_USERNAME,
        checked=450,
        total=5203,
        on_tap=lambda: clicked.append(1),
    )
    assert banner is not None
    assert banner.on_click is not None
    banner.on_click(None)
    assert clicked == [1]


def test_results_cache_keeps_every_query():
    state.results_cache.clear()
    for i in range(35):
        state.set_cached_result(
            MODE_USERNAME, f"user_{i}", {"query": f"user_{i}", "total": 100}
        )

    # No artificial cache cap — every query stays retrievable.
    assert len(state.results_cache) == 35
    assert state.get_cached_result(MODE_USERNAME, "user_0") is not None
    assert state.get_cached_result(MODE_USERNAME, "user_34") is not None


def test_open_cached_username_result(fake_page):
    controller = AppController(fake_page)
    results_shown = []
    controller._controller_methods = MagicMock()
    controller._controller_methods.show_results = lambda: results_shown.append(1)

    state.results_cache.clear()
    state.set_cached_result(
        MODE_USERNAME,
        "alice",
        {
            "query": "alice",
            "mode": MODE_USERNAME,
            "total": 5203,
            "checked": 5203,
            "found": [
                {
                    "site_name": "GitHub",
                    "url_main": "https://github.com",
                    "url_user": "https://github.com/alice",
                    "status": "Claimed",
                    "http_status": "200",
                    "query_time": 0.45,
                    "tags": ["coding"],
                }
            ],
            "not_found": [],
            "errors": [],
            "enrichments": {"https://github.com/alice": {"name": "Alice Smith"}},
        },
    )

    success = controller.open_cached_result("alice", MODE_USERNAME)
    assert success is True
    assert state.search_mode == MODE_USERNAME
    assert state.current_username == "alice"
    assert state.last_results_username == "alice"
    assert any(
        getattr(result, "site_name", "") == "GitHub"
        for result in state.last_results.values()
    )
    assert len(state.search_progress.found) == 1
    assert state.search_progress.found[0].site_name == "GitHub"
    assert state.search_progress.is_running is False
    assert state.is_searching is False
    assert "https://github.com/alice" in state.enrichments
    assert results_shown == [1]


def test_open_cached_username_restores_recursive_candidates(fake_page):
    controller = AppController(fake_page)
    controller._controller_methods = MagicMock()
    controller._controller_methods.show_results = lambda: None

    state.results_cache.clear()
    state.set_cached_result(
        MODE_USERNAME,
        "alice",
        {
            "query": "alice",
            "mode": MODE_USERNAME,
            "total": 1,
            "checked": 1,
            "found": [],
            "not_found": [],
            "errors": [],
            "recursion": {
                "targets": 1,
                "new_ids": ["bob"],
                "candidates": [{"value": "bob", "id_type": "username"}],
            },
        },
    )
    assert controller.open_cached_result("alice", MODE_USERNAME) is True
    assert state.recursive_targets == 1
    assert state.recursive_candidates == [{"value": "bob", "id_type": "username"}]

    # Older snapshots predate recursive_candidates; recover them as usernames.
    state.set_cached_result(
        MODE_USERNAME,
        "carol",
        {
            "query": "carol",
            "mode": MODE_USERNAME,
            "total": 1,
            "checked": 1,
            "recursion": {"targets": 1, "new_ids": ["dave"]},
        },
    )
    assert controller.open_cached_result("carol", MODE_USERNAME) is True
    assert state.recursive_targets == 1
    assert state.recursive_candidates == [{"value": "dave", "id_type": "username"}]


def test_open_cached_email_result(fake_page):
    controller = AppController(fake_page)
    results_shown = []
    controller._controller_methods = MagicMock()
    controller._controller_methods.show_results = lambda: results_shown.append(1)

    state.results_cache.clear()
    state.set_cached_result(
        MODE_EMAIL,
        "bob@example.com",
        {
            "query": "bob@example.com",
            "mode": MODE_EMAIL,
            "total": 121,
            "checked": 121,
            "email_results": [
                {
                    "name": "adobe",
                    "domain": "adobe.com",
                    "method": "password recovery",
                    "exists": True,
                    "emailrecovery": "b***@example.com",
                }
            ],
        },
    )

    success = controller.open_cached_result("bob@example.com", MODE_EMAIL)
    assert success is True
    assert state.search_mode == MODE_EMAIL
    assert state.current_username == "bob@example.com"
    assert state.email_results_address == "bob@example.com"
    assert len(state.email_results) == 1
    assert state.email_results[0]["name"] == "adobe"
    assert len(state.search_progress.found) == 1
    assert state.search_progress.is_running is False
    assert state.is_searching is False
    assert results_shown == [1]


def test_open_cached_result_non_existent(fake_page):
    controller = AppController(fake_page)
    state.results_cache.clear()
    assert controller.open_cached_result("non_existent_user", MODE_USERNAME) is False


def test_cached_email_does_not_kill_a_live_username_scan(fake_page):
    controller = AppController(fake_page)
    controller._controller_methods = MagicMock()
    controller._controller_methods.show_results = lambda: None

    state.results_cache.clear()
    state.set_cached_result(
        MODE_EMAIL,
        "bob@example.com",
        {
            "query": "bob@example.com",
            "mode": MODE_EMAIL,
            "total": 181,
            "checked": 181,
            "email_results": [{"name": "adobe", "exists": True}],
        },
    )
    state.username_searching = True
    state.is_searching = True
    state.current_username = "alice"
    live = SearchProgress(username="alice", total_sites=100, is_running=True)
    state.username_progress = live

    assert controller.open_cached_result("bob@example.com", MODE_EMAIL) is True
    assert state.email_results[0]["name"] == "adobe"
    # The independent username engine keeps running and keeps its own target.
    assert state.username_searching is True
    assert state.is_searching is True
    assert state.current_username == "alice"
    assert state.username_progress is live


def test_cached_username_does_not_kill_a_live_email_scan(fake_page):
    controller = AppController(fake_page)
    controller._controller_methods = MagicMock()
    controller._controller_methods.show_results = lambda: None

    state.results_cache.clear()
    state.set_cached_result(
        MODE_USERNAME,
        "alice",
        {
            "query": "alice",
            "mode": MODE_USERNAME,
            "total": 100,
            "checked": 100,
            "found": [],
            "not_found": [],
            "errors": [],
        },
    )
    state.email_searching = True
    state.is_searching = True
    state.email_current = "a@b.co"
    live = EmailSearchProgress(
        email="a@b.co", total_modules=181, checked_modules=10, is_running=True
    )
    state.email_progress = live

    assert controller.open_cached_result("alice", MODE_USERNAME) is True
    assert state.email_searching is True
    assert state.is_searching is True
    assert state.email_progress is live


def test_resume_surface_follows_the_one_live_scan(fake_page):
    controller = AppController(fake_page)
    state.search_mode = MODE_EMAIL
    state.username_searching = True
    state.is_searching = True
    live = SearchProgress(username="alice", total_sites=100, is_running=True)
    state.username_progress = live
    registry.begin(MODE_USERNAME, "alice", object())

    controller._select_resume_surface()
    assert state.search_mode == MODE_USERNAME
    assert state.search_progress is live
    assert state.pending_view is None


def test_resume_surface_does_not_guess_between_two_live_scans(fake_page):
    controller = AppController(fake_page)
    state.search_mode = MODE_EMAIL
    state.username_searching = True
    state.email_searching = True
    state.is_searching = True
    registry.begin(MODE_USERNAME, "alice", object())
    registry.begin(MODE_EMAIL, "a@b.co", object())

    controller._select_resume_surface()
    assert state.pending_view == "dashboard"
    assert state.search_mode == MODE_EMAIL


def test_resume_surface_clears_a_stale_mode_flag(fake_page):
    controller = AppController(fake_page)
    state.search_mode = MODE_USERNAME
    state.username_searching = True
    state.email_searching = True  # stale from a scan that already died
    state.is_searching = True
    state.username_progress = SearchProgress(username="alice", is_running=True)
    registry.begin(MODE_USERNAME, "alice", object())

    controller._select_resume_surface()
    assert state.username_searching is True
    assert state.email_searching is False
    assert state.is_searching is True


def test_resume_surface_waits_for_the_first_progress_snapshot(fake_page):
    controller = AppController(fake_page)
    state.search_mode = MODE_EMAIL
    state.username_progress = None
    registry.begin(MODE_USERNAME, "alice", object())

    controller._select_resume_surface()
    assert state.pending_view == "dashboard"
    assert state.search_mode == MODE_USERNAME
    assert state.is_searching is True


def test_resume_surface_respects_a_notification_intent(fake_page):
    controller = AppController(fake_page)
    state.pending_view = "results"
    state.pending_target = "alice"
    state.search_mode = MODE_EMAIL
    state.username_searching = True
    registry.begin(MODE_USERNAME, "alice", object())

    controller._select_resume_surface()
    assert state.pending_view == "results"
    assert state.pending_target == "alice"
    assert state.search_mode == MODE_EMAIL


def test_resume_surface_follows_a_live_phone_scan(fake_page):
    controller = AppController(fake_page)
    state.search_mode = MODE_EMAIL
    state.phone_searching = True
    state.phone_current = "+2348031234567"
    progress = PhoneSearchProgress("+2348031234567", "NG")
    progress.metadata = build_metadata("+2348031234567")
    state.phone_progress = progress
    registry.begin(MODE_PHONE, "+2348031234567", object())

    controller._select_resume_surface()
    assert state.search_mode == MODE_PHONE
    assert state.phone_searching is True
    assert state.search_progress is progress


def test_open_cached_phone_result(fake_page):
    controller = AppController(fake_page)
    controller._controller_methods = MagicMock()
    controller._controller_methods.show_results = lambda: None
    metadata = build_metadata("+2348031234567")
    state.results_cache.clear()
    state.set_cached_result(
        MODE_PHONE,
        metadata.e164,
        {
            "query": metadata.e164,
            "mode": MODE_PHONE,
            "total": 2,
            "checked": 2,
            "metadata": metadata.to_dict(),
            "results": [
                PhoneResult(
                    "Facebook", "Social", "Claimed", metadata.e164
                ).to_dict(),
                PhoneResult(
                    "Amazon", "Shopping", "Available", metadata.e164
                ).to_dict(),
            ],
        },
    )

    assert controller.open_cached_result(metadata.e164, MODE_PHONE) is True
    assert state.search_mode == MODE_PHONE
    assert state.phone_current == metadata.e164
    assert state.phone_progress is not None
    assert len(state.phone_progress.results) == 2
    assert state.phone_progress.metadata.carrier == "MTN"



def test_smart_reattach_to_ongoing_search(fake_page):
    controller = AppController(fake_page)
    controller._controller_methods = MagicMock()
    results_shown = []
    controller._controller_methods.show_results = lambda: results_shown.append(1)

    # Simulate ongoing search
    state.is_searching = True
    state.username_searching = True
    state.current_username = "alice"
    state.search_mode = MODE_USERNAME
    orig_progress = SearchProgress(username="alice", total_sites=5203, is_running=True)
    state.username_progress = orig_progress
    state.search_progress = orig_progress

    # Mock service so if search was actually executed, it would fail
    controller.sherlock_service = MagicMock()
    controller.sherlock_service.search = MagicMock()

    async def scenario():
        # Start search for exact same username
        await controller.start_search("alice")
        # Should not have called sherlock_service.search again
        assert controller.sherlock_service.search.call_count == 0
        # Progress object should be the exact same active instance
        assert state.search_progress is orig_progress
        assert state.is_searching is True
        assert results_shown == [1]

    asyncio.run(scenario())
